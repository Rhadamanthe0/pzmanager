#!/bin/bash
# pz.sh - Gestion du serveur Project Zomboid
# Usage: ./pz.sh <start|stop|restart|status> [délai] [options]
# Options: --reason TEXT, --maintenance, --automatic, --silent
# Lock partagé avec modcheck/maintenance pour éviter les conflits

set -euo pipefail

readonly SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
source "${SCRIPT_DIR}/../lib/common.sh"
case "${1:-}" in
    stop|status) source_env --stop ;;
    *) source_env ;;
esac

readonly -a ACTION_ARGS=("$@")
readonly ACTION="${1:-}"
SILENT_MODE=false
REASON=""
IS_AUTOMATIC=false
IS_MAINTENANCE=false

# Delay: use $2 only if it's an explicit delay token, otherwise "auto".
# "auto" is resolved from the connected-player count at shutdown time
# (>=2 joueurs -> 5m, 1 joueur -> 2m, 0 joueur -> now). This also lets
# `restart --reason "..."` work without a leading delay token.
if [[ -n "${2:-}" && "$2" =~ ^(30m|15m|5m|2m|30s|now|auto)$ ]]; then
    DELAY="$2"
else
    DELAY="auto"
fi

# Parse named arguments
while [[ $# -gt 0 ]]; do
    case "$1" in
        --silent)
            SILENT_MODE=true
            shift
            ;;
        --automatic)
            IS_AUTOMATIC=true
            shift
            ;;
        --maintenance)
            IS_MAINTENANCE=true
            shift
            ;;
        --reason)
            # Garde explicite : sous set -u, un « --reason » final sans texte
            # sortait sur un message bash brut (« $2 : variable sans liaison »),
            # illisible pour qui tape la commande depuis Discord.
            [[ $# -ge 2 ]] || die "--reason attend un texte (ex: --reason \"Ajout de mods\")"
            REASON="$2"
            shift 2
            ;;
        --reason=*)
            REASON="${1#--reason=}"
            shift
            ;;
        *)
            shift
            ;;
    esac
done

# Valider les arguments avant d'attendre ou de partager une demande. Les appels
# internes participent au WORLD hérité et en prouvent toujours la détention.
case "$ACTION" in
    start|stop|restart)
        if [[ "${PZ_WORLD_LOCK_DEPTH:-0}" == 0 && -z "${PZ_WORLD_LOCK_FD:-}" ]]; then
            exec python3 "${SCRIPT_DIR}/../lib/server_action_queue.py" -- "$0" "${ACTION_ARGS[@]}"
        fi
        ;;
esac

send_discord() {
    [[ "$SILENT_MODE" == true ]] && return 0
    notify "$1"
}

# Verrou d'opération stop/restart : interdit deux arrêts/redémarrages simultanés.
# C'est le garde-fou contre l'incident du 2026-07-20 (un 2e `pzm server restart`
# lancé pendant le 1er -> `quit` en plein chargement de map -> crash-loop B42).
# Le verrou est libéré automatiquement par le noyau à la mort du process (pas de
# verrou fantôme). Tenu pour TOUTE la durée de pz.sh (préavis + arrêt + backup +
# démarrage). try_lock (common.sh) alloue le descripteur : le numéro codé en dur
# valait aussi 201 dans dataBackup.sh, que ce script APPELLE — ça marchait, mais
# par chance, et la lecture laissait croire à un conflit.
# La console a-t-elle CONSOMMÉ la dernière commande envoyée ?
#
# Le jeu émet « command entered via server console » depuis le thread console,
# indépendamment de la boucle principale. D'où deux pannes très différentes qui
# donnaient jusqu'ici le même message « console muette » :
#   - pas d'écho  -> la console ne lit plus le FIFO (vraie console morte) ;
#   - écho mais pas de résultat -> la console lit, mais la BOUCLE DE JEU est
#     gelée et n'exécute jamais la commande.
# Le 03/09/2026 à 19:08 c'était le second cas : le `quit` a bien été accusé
# réception, la frame était figée à f:88543 depuis 18:59. Le pronostic (arrêt
# brutal) était bon, le diagnostic affiché était faux.
console_echoed_recently() {
    local since="${1:-60}"
    journalctl --user -u "${PZ_SERVICE_NAME}" --since "-${since}s" --no-pager 2>/dev/null \
        | grep -cF "command entered via server console" | grep -qvx 0
}

# Dernière frame connue du log de jeu (vide si aucune).
last_game_frame() {
    local line frame latest=""
    while IFS= read -r line; do
        frame="$(game_log_frame "$line")" || continue
        latest="$frame"
    done < <(journalctl --user -u "${PZ_SERVICE_NAME}" -n 400 --no-pager -o cat 2>/dev/null || true)
    [[ -z "$latest" ]] || printf '%s\n' "$latest"
    # Absence de frame = diagnostic inconnu, jamais un motif d'abandon d'arrêt.
    return 0
}

# Nombre de joueurs actuellement connectés.
#   "0"     = serveur arrêté, ou serveur qui répond « 0 joueur »
#   ""      = INDÉTERMINÉ (la console n'a rien renvoyé d'exploitable)
# La distinction est essentielle : renvoyer 0 dans le cas indéterminé faisait
# choisir le délai « now » à delay_for_player_count, donc un arrêt SANS AUCUN
# préavis. Or le scrape journald de sendCommand.sh rate sa fenêtre précisément
# quand la boucle principale est gelée — c'est-à-dire au moment où on redémarre,
# avec des joueurs connectés. On préfère un préavis inutile à un kick surprise.
count_connected_players() {
    server_is_active || { echo 0; return; }
    local out n
    out="$("${SCRIPT_DIR}/../internal/sendCommand.sh" players 2>/dev/null || true)"
    n="$(printf '%s\n' "$out" | grep -oE 'Players connected \([0-9]+\)' | grep -oE '[0-9]+' | head -1)"
    [[ "$n" =~ ^[0-9]+$ ]] && echo "$n" || echo ""
}

# Mappe un nombre de joueurs vers un délai :
#   >=2 -> 5m, 1 -> 2m, 0 -> now (aucun avertissement).
delay_for_player_count() {
    local n="$1"
    if   (( n >= 2 )); then echo "5m"
    elif (( n == 1 )); then echo "2m"
    else                    echo "now"
    fi
}

# Envoie le même message en jeu et sur Discord. $2 = préfixe Discord seulement
# (ex. "@here "), qui n'a pas de sens dans le chat du serveur.
send_msg() {
    local msg="$1" discord_prefix="${2:-}"
    "${SCRIPT_DIR}/../internal/sendCommand.sh" servermsg "$msg" --no-output
    send_discord "${discord_prefix}${msg}"
}

# L'origine (manuelle/automatique) est TOUJOURS affichée, motif ou pas : sans
# elle, un arrêt manuel sans --reason est indistinguable d'un arrêt programmé.
format_context() {
    local action="$1"
    local msg="$action"
    local origin="Lancé manuellement"

    [[ "$IS_AUTOMATIC" == true ]] && origin="Lancé automatiquement"

    if [[ -n "$REASON" ]]; then
        msg="$msg ($origin - $REASON)"
    else
        msg="$msg ($origin)"
    fi
    echo "$msg"
}

warn_players() {
    local action_type="$1"
    [[ "$DELAY" == "now" ]] && return 0
    server_is_active || return 0

    local -A delays=(
        ["30m"]="30_MINUTES:900 15_MINUTES:600 5_MINUTES:180 2_MINUTES:90 30_SECONDES:30"
        ["15m"]="15_MINUTES:600 5_MINUTES:180 2_MINUTES:90 30_SECONDES:30"
        ["5m"]="5_MINUTES:180 2_MINUTES:90 30_SECONDES:30"
        ["2m"]="2_MINUTES:90 30_SECONDES:30"
        ["30s"]="30_SECONDES:30"
    )

    echo "Envoi des avertissements ($DELAY)..."

    # Determine display action type
    local display_action="$action_type"
    if [[ "$IS_MAINTENANCE" == true ]]; then
        display_action="MAINTENANCE"
    fi

    local first=true
    for entry in ${delays[$DELAY]}; do
        local label="${entry%%:*}" secs="${entry##*:}"
        local simple_msg="ATTENTION : ${display_action} DANS ${label//_/ } !"

        if $first; then
            # Premier avertissement : @here + le motif. format_context ""
            # rend le suffixe seul (jamais vide, cf. plus haut).
            send_msg "${simple_msg}$(format_context "")" "@here "
            first=false
        else
            # Avertissements suivants : message simple, sans ping ni motif.
            send_msg "$simple_msg"
        fi
        sleep "$secs"
    done

    # Message final : le motif a déjà été donné sur le premier avertissement
    # (avec @here), on ne le répète pas ici — juste le marqueur « ça part ».
    if [[ "$IS_MAINTENANCE" == true ]]; then
        send_msg "DÉBUT MAINTENANCE"
    else
        send_msg "$display_action"
    fi
    sleep 5
}

# Observer l'état complet : un bus indisponible ne vaut jamais « arrêté ».
# Une activation peut seulement être attendue, pas interrompue avant readiness.
shutdown_server_state() {
    python3 - "${SCRIPT_DIR}/../lib" "$PZ_SERVICE_NAME" <<'PYSTOPSTATE'
import sys
sys.path.insert(0, sys.argv[1])
from service_process import stopped_without_process
from snapshot_consistency import probe
state = probe(sys.argv[2])
if stopped_without_process(state):
    # « failed » sans aucun processus du jeu : arrêté, sans fermeture propre.
    print(state['ActiveState'])
elif (state.get('ok') and state.get('LoadState') == 'loaded'
      and str(state.get('MainPID', '')).isdigit()
      and str(state.get('ControlPID', '')).isdigit()
      and ((state.get('ActiveState') == 'active' and int(state['MainPID']) > 0
            and state['ControlPID'] == '0') or state.get('ActiveState') == 'activating')):
    print(state['ActiveState'])
else:
    print('État serveur non prouvé pour un arrêt sûr.', file=sys.stderr)
    raise SystemExit(1)
PYSTOPSTATE
}

shutdown_server() {
    local action="$1"
    try_acquire_maintenance_lock || true

    # Ne jamais agir sur un serveur qui charge encore la map : un `quit`/stop
    # pendant le boot fait planter B42 (NPE IsoMetaGrid.save, grid=null) ->
    # crash-loop. On attend la fin du boot courant AVANT préavis, comptage et
    # arrêt. Cas normal (serveur déjà prêt) : retour immédiat.
    local state boot_deadline=$((SECONDS + 300)) remaining
    state="$(shutdown_server_state)" || return 1
    while [[ "$state" == activating ]]; do
        (( SECONDS < boot_deadline )) || { log "Arrêt annulé : activation toujours en cours."; return 1; }
        sleep 1
        state="$(shutdown_server_state)" || return 1
    done
    remaining=$((boot_deadline - SECONDS))
    if [[ "$state" == active ]] && ! wait_for_server_ready "$remaining"; then
        log "AVERTISSEMENT : la boucle de jeu n'a toujours pas démarré (timeout)."
        log "  Le serveur charge encore, ou son chargement est bloqué (cas du 02/09/2026)."
        log "  Arrêt annulé : aucune preuve que le serveur peut sauvegarder."
        log "  Vérifie le journal avant de décider d'un arrêt forcé avec systemctl."
        return 1
    fi

    # Sonde de vivacité de la console, faite UNE fois puis réutilisée pour le
    # délai auto. Elle était jusqu'ici lancée UNIQUEMENT en délai auto, et son
    # résultat « indéterminé » servait seulement à choisir un préavis prudent.
    #
    # Or une console muette veut dire quelque chose de bien plus grave : l'arrêt
    # repose ENTIÈREMENT sur le `quit` que l'ExecStop écrit dans le même FIFO.
    # Si la console ne lit plus, le `quit` reste dans le tampon du tube, le
    # service ne s'arrête jamais de lui-même, et systemd finit par le SIGKILL au
    # bout de TimeoutStopSec (120 s) — sans sauvegarde. C'est exactement le
    # déroulé du 02/09/2026 à 13:45. Les avertissements en jeu passent d'ailleurs
    # par ce même canal : ils ne seraient lus par personne non plus.
    #
    # On ne peut pas y remédier ici, mais on peut le DIRE, au lieu de laisser
    # l'opérateur découvrir un « Failed with result 'timeout' » deux minutes plus
    # tard sans explication.
    local players=""
    if server_is_active; then
        players="$(count_connected_players)"
        if [[ -z "$players" ]]; then
            # Un comptage absent ne prouve ni une console morte ni un gel.
            # Rapporter seulement l'observation et garder un préavis prudent.
            local frame; frame="$(last_game_frame)"
            if console_echoed_recently 60; then
                log "AVERTISSEMENT : un écho console récent existe, mais le comptage players reste indéterminé."
                log "  Une réponse lente, intercalée ou bloquée reste possible ; l'écho seul"
                log "  ne prouve pas un gel${frame:+ (dernière frame observée : f:${frame})}."
                send_discord "⚠️ Réponse players indéterminée avant l'arrêt${frame:+ (dernière frame f:${frame})} — écho console récent, sans preuve de gel ; vérifier les diagnostics si la fermeture tarde."
            else
                log "AVERTISSEMENT : aucun écho console récent ni comptage players exploitable."
                send_discord "⚠️ Console indéterminée avant l'arrêt — aucune réponse exploitable ; le redémarrage pourrait se terminer par un arrêt brutal."
            fi
            log "  Le 'quit' passe par le même canal ; s'il n'aboutit pas, systemd"
            log "  conserve le délai de 120 s, puis un arrêt forcé reste possible."
            log "  Le diagnostic de fermeture lente capture avant cette échéance."
            log "  Le dernier backup horaire reste le point de restauration."
        fi
    fi

    # Délai automatique selon le nombre de joueurs connectés
    if [[ "$DELAY" == "auto" ]]; then
        if [[ -z "$players" ]]; then
            # Comptage impossible : on ne sait pas si la salle est vide ou pleine,
            # donc on préavise comme s'il y avait du monde.
            DELAY="2m"
            echo "Délai auto : nombre de joueurs indéterminé → $DELAY par sécurité"
        else
            DELAY="$(delay_for_player_count "$players")"
            echo "Délai auto (${players} joueur(s) connecté(s)) → $DELAY"
        fi
    fi

    if [[ "$DELAY" == "now" ]]; then
        local context_msg; context_msg="$(format_context "$action IMMÉDIAT")"
        send_discord "@here $context_msg"
    else
        warn_players "$action"
    fi

    state="$(shutdown_server_state)" || return 1
    case "$state" in
        active)
            echo "Arrêt du service..."
            systemctl --user stop "${PZ_SERVICE_NAME}"
            sleep 5
            ;;
        inactive|failed) ;;
        *) log "Arrêt annulé : état serveur en transition."; return 1 ;;
    esac
    state="$(shutdown_server_state)" || return 1
    case "$state" in
        inactive) ;;
        failed)
            log "AVERTISSEMENT : service arrêté en échec, aucun processus du jeu ne reste."
            log "  La dernière sauvegarde du jeu n'est pas garantie ; le monde est copié en l'état."
            send_discord "⚠️ Serveur arrêté en échec (jeu tué ou planté) : les dernières minutes de jeu peuvent être perdues."
            ;;
        *) log "Arrêt non prouvé après la commande stop."; return 1 ;;
    esac

    echo "Sauvegarde..."
    if ! "${SCRIPT_DIR}/../backup/dataBackup.sh"; then
        log "Serveur arrêté, mais sauvegarde non effectuée : vérifier la configuration et le diagnostic ci-dessus."
        return 1
    fi
}

# systemd cannot inherit our WORLD FD. A private one-shot broker transfers the
# same open file description to the authorized start-pre process via SCM_RIGHTS.
PZ_WRITING_START_TOKEN=""
PZ_WRITING_START_LOCK=""
clear_writing_start_admission() {
    if [[ -n "$PZ_WRITING_START_TOKEN" ]]; then
        python3 "${SCRIPT_DIR}/../internal/writing_start_admission.py" clear \
            --lock-path "$PZ_WRITING_START_LOCK" --token "$PZ_WRITING_START_TOKEN" || return
        PZ_WRITING_START_TOKEN=""
    fi
}
start_with_writing_admission() {
    python3 "${SCRIPT_DIR}/../lib/world_transaction.py" check --world "$PZ_SOURCE_DIR" \
        || die "Une opération monde inachevée exige une récupération explicite."
    local start_owner_pid="$BASHPID"
    local -a ready_options=()
    [[ "$SILENT_MODE" == true ]] && ready_options+=(--quiet-ready)
    PZ_WRITING_START_LOCK="$(world_lock_path)"
    PZ_WRITING_START_TOKEN="$(python3 "${SCRIPT_DIR}/../internal/writing_start_admission.py" prepare \
        --lock-path "$PZ_WRITING_START_LOCK" --pid "$start_owner_pid" --fd "$PZ_WORLD_LOCK_FD" --unit "$PZ_SERVICE_NAME" "${ready_options[@]}")"
    trap clear_writing_start_admission EXIT
    systemctl --user start "${PZ_SERVICE_NAME}"
    clear_writing_start_admission
    trap - EXIT
}

do_start() {
    # C1 : verrou monde AVANT serverctl (ordre WORLD -> SERVERCTL, réentrant
    # pour les enfants : maintenance/reset qui appellent `pz.sh ...` participent
    # au lieu de se bloquer). Tenu pendant tout l'arrêt/démarrage : un wipe,
    # restore, reset ou backup --required concurrent est exclu.
    acquire_world_lock --required || exit 1
    acquire_serverctl_lock_or_die
    echo "Démarrage du service..."
    start_with_writing_admission
    # Only send message if started with reason but NOT a maintenance
    # (maintenance already sends DÉBUT MAINTENANCE before shutdown)
    if [[ -n "$REASON" ]] && [[ "$IS_MAINTENANCE" != true ]]; then
        local context_msg; context_msg="$(format_context "Serveur démarré")"
        send_discord "$context_msg"
    fi
    echo "Terminé."
    release_world_lock
}

do_stop() {
    # C1 : voir do_start (ordre WORLD -> SERVERCTL).
    acquire_world_lock --required || exit 1
    acquire_serverctl_lock_or_die
    shutdown_server "ARRÊT"
    echo "Terminé."
    release_world_lock
}

do_restart() {
    # C1 : voir do_start (ordre WORLD -> SERVERCTL).
    acquire_world_lock --required || exit 1
    acquire_serverctl_lock_or_die
    shutdown_server "REDÉMARRAGE"
    echo "Démarrage du service..."
    start_with_writing_admission
    echo "Terminé."
    release_world_lock
}

do_status() {
    echo "=== Project Zomboid Server Status ==="
    echo ""

    local state; state="$(server_state)"
    case "$state" in
        active)
            echo "Status: RUNNING"
            echo "Active since: $(systemctl --user show "${PZ_SERVICE_NAME}" -p ActiveEnterTimestamp --value)"
            [[ -p "${PZ_CONTROL_PIPE}" ]] && echo "Control pipe: Available" || echo "Control pipe: Not available"
            ;;
        inactive|failed)
            [[ "$state" == inactive ]] && echo "Status: STOPPED" || echo "Status: FAILED"
            local result; result="$(systemctl --user show "${PZ_SERVICE_NAME}" -p Result --value)"
            [[ "$result" != "success" ]] && echo "Last exit: $result"
            ;;
        activating) echo "Status: ACTIVATING" ;;
        deactivating) echo "Status: DEACTIVATING" ;;
        error)
            echo "Status: UNKNOWN"
            echo "ERREUR: état systemd de ${PZ_SERVICE_NAME} indisponible (systemctl --user)." >&2
            return 1
            ;;
        *) echo "Status: UNKNOWN" ;;
    esac

    [[ -L "${BACKUP_LATEST_LINK}" ]] && echo "Last backup: $(stat -c %y "${BACKUP_LATEST_LINK}" | cut -d. -f1)"

    echo ""
    echo "=== Recent Logs (last 30 lines) ==="
    journalctl --user -u "${PZ_SERVICE_NAME}" -n 30 --no-pager
}

case "$ACTION" in
    start)   do_start ;;
    stop)    do_stop ;;
    restart) do_restart ;;
    status)  do_status ;;
    *)
        echo "Usage: pzm server <start|stop|restart|status> [délai] [options]"
        echo "Délais: 30m|15m|5m|2m|30s|now|auto (défaut: auto)"
        echo "  auto = 5m si >=2 joueurs, 2m si 1 joueur, now si 0 joueur"
        echo "Options:"
        echo "  --reason=TEXT   Raison de l'action (ex: 'Maintenance', 'Mods')"
        echo "  --automatic     Marquer l'action comme automatique"
        echo "  --silent        Supprimer les messages Discord"
        exit 1
        ;;
esac
