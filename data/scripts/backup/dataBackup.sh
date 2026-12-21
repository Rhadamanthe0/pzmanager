#!/bin/bash
# ------------------------------------------------------------------------------
# dataBackup.sh - Incremental Zomboid data backup
# ------------------------------------------------------------------------------
# Backs up Saves/, db/, Server/, Lua/ with hardlinks (rsync --link-dest)
# (Lua/ = données des mods côté serveur, ex. rôles et modération Aegis)
# Triggers in-game save if server is running
# Rétention GFS (prune_gfs) : horaire récent, puis 6h, puis journalier (voir .env)
# ------------------------------------------------------------------------------

set -euo pipefail

readonly SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"

source "${SCRIPT_DIR}/../lib/common.sh"
source "${SCRIPT_DIR}/../lib/backup_content.sh"
source_env

# Bash lit les fichiers au fil de l'eau : une mise à jour pendant rsync peut
# déplacer la suite et faire exécuter un fragment (incident du 11/10/2026).
# Le corps de cette fonction est lu EN ENTIER avant la première copie.
backup_main() {

# --snapshot-only : crée un snapshot NORMAL (backup_<ts>, comme le backup horaire)
# sans déclencher la sauvegarde in-game ni le prune GFS. Utilisé par les opérations
# destructrices (purge whitelist, wipe de tuiles) pour se garder un filet de sécurité
# = un vrai snapshot (visible dans `pzm backup list`, purgé par le timer horaire),
# au lieu d'un dossier à part bizarrement nommé. On saute le save (serveur arrêté /
# en cours de boot dans ces cas) et le prune (laissé au timer horaire, pour ne pas
# traîner des centaines d'unlink() dans le chemin d'un ExecStartPre / d'un wipe).
# --required : échoue (exit 1) au lieu de sauter (exit 0) si un verrou est occupé.
# Sans --required (timer horaire...), un run concurrent est sauté proprement avec
# le message structuré BACKUP_SKIPPED_LOCK (un `exit 0` silencieux se lisait
# comme un succès). Avec --required, l'appelant exige la garantie du snapshot.
SNAPSHOT_ONLY=0
REQUIRED=0
CONSISTENT=0
for arg in "$@"; do
    case "$arg" in
        --snapshot-only) SNAPSHOT_ONLY=1 ;;
        --required) REQUIRED=1 ;;
        --consistent) CONSISTENT=1; REQUIRED=1 ;;
        *) die "Option inconnue: $arg (options : --snapshot-only, --required, --consistent)" ;;
    esac
done

refuse_missing_world() {
    notify "Sauvegarde refusée : le monde ou sa base a disparu de la source. Les anciennes sauvegardes sont gardées — intervention manuelle requise."
    die "Monde ou base absent de la source : rien n'est publié ni supprimé."
}

# C1 : verrou monde AVANT le verrou backup (ordre WORLD -> spécifique,
# réentrant : les snapshots --snapshot-only appelés PAR une opération qui
# tient déjà le monde — purge, wipe — participent au lieu de se bloquer).
# En mode normal (timer), un monde occupé = run sauté (exit 0,
# BACKUP_SKIPPED_LOCK) ; en --required, c'est une erreur (exit 1).
if [[ "$REQUIRED" == "1" ]]; then
    if ! acquire_world_lock --required; then
        # C2 : en --required le snapshot est exigé : échec fail-closed (exit 1)
        # avec message structuré grep-able (pas le skip silencieux du timer).
        echo "BACKUP_REQUIRED_LOCKED $(world_lock_path) — snapshot exigé mais verrou monde occupé."
        exit 1
    fi
elif ! acquire_world_lock --try; then
    # Le modcheck tient le verrou monde pendant ses sondes (constat de
    # sécurité, 10/2026 : collision possible avec le backup horaire, qui
    # skippait sans réessai). Directive du propriétaire (10/2026) : réessayer
    # ~60 fois à 10 s d'intervalle avant de sauter le run. En --required,
    # échec immédiat inchangé (ExecStartPre : pas d'attente au démarrage).
    # PZ_WORLD_LOCK_RETRIES / PZ_WORLD_LOCK_RETRY_DELAY : coutures de test.
    echo "BACKUP_WAITING_LOCK $(world_lock_path) — opération monde en cours, attente avant skip."
    _pz_lock_tries=0
    _pz_lock_max="${PZ_WORLD_LOCK_RETRIES:-60}"
    _pz_lock_wait="${PZ_WORLD_LOCK_RETRY_DELAY:-10}"
    [[ "$_pz_lock_max" =~ ^[0-9]+$ ]] || _pz_lock_max=60
    [[ "$_pz_lock_wait" =~ ^[0-9]+$ ]] || _pz_lock_wait=10
    while (( _pz_lock_tries < _pz_lock_max )) && ! acquire_world_lock --try; do
        sleep "$_pz_lock_wait"
        _pz_lock_tries=$(( _pz_lock_tries + 1 ))
    done
    unset _pz_lock_tries _pz_lock_max _pz_lock_wait
    if acquire_world_lock --try; then
        echo "BACKUP_WAITING_LOCK OK — verrou monde acquis après attente."
    else
        echo "BACKUP_SKIPPED_LOCK $(world_lock_path) — run ignoré (opération monde en cours)."
        exit 0
    fi
fi

# Une copie sans monde pousserait les vrais snapshots hors de la rétention.
# Contrôle sous verrou monde, et avant celui du répertoire : une source absente
# doit alerter aussi.
require_known_world "$PZ_SOURCE_DIR" || refuse_missing_world
validate_directory "${PZ_SOURCE_DIR}" "Répertoire source Zomboid"

# A forensic best-effort copy remains available during recovery. Only a
# consistent recovery point requires a clean journal, under the WORLD lock.
if [[ "$CONSISTENT" == 1 ]]; then
    python3 "${SCRIPT_DIR}/../lib/world_transaction.py" check --world "$PZ_SOURCE_DIR" || exit 1
fi
ensure_directory "${BACKUP_DIR}"

# Le verrou monde est acquis AVANT de choisir l'affinité : aucun start concurrent
# ne peut libérer les cœurs réservés pendant que la JVM tourne. Une scope
# hérite des FD (dont WORLD/SERVERCTL), contrairement à une nouvelle service.
# Le parent reste dans son unité, attend l'enfant et propage les interruptions.
if [[ "${PZ_BACKUP_CPU_SCOPED:-0}" != "1" ]]; then
    cpu_quota=200
    cpu_list="${BACKUP_CPU_LIST:-}"
    state_info="$(systemctl --user show "${PZ_SERVICE_NAME}" -p ActiveState -p SubState -p MainPID 2>/dev/null)" \
        || state_info=""
    state_value=$(awk -F= '$1 == "ActiveState" {print $2}' <<< "$state_info")
    sub_value=$(awk -F= '$1 == "SubState" {print $2}' <<< "$state_info")
    main_value=$(awk -F= '$1 == "MainPID" {print $2}' <<< "$state_info")
    # ExecStartPre ne lance la JVM qu'après le retour du snapshot préalable.
    # Tout état ambigu / bus indisponible reste à 200%, avec l'affinité live.
    if [[ "$main_value" == "0" ]] && { [[ "$state_value" == "inactive" ]] \
        || [[ "$state_value" == "activating" && "$sub_value" == "start-pre" ]]; }; then
        cpu_list="" # Pas de confinement au cœur réservé quand la JVM est absente.
    fi
    cpu_scope="pz-backup-cpu-$$.scope"
    source "${SCRIPT_DIR}/../lib/systemd_scope.sh"
    scope_noexpand="$(pz_scope_noexpand_arg)" || die "Options de la scope de sauvegarde non vérifiées."
    scope_args=(--user --scope --slice=pz.slice --quiet --collect
        --unit="$cpu_scope" --property="CPUQuota=${cpu_quota}%" --property=CPUWeight=10)
    [[ -z "$scope_noexpand" ]] || scope_args+=("$scope_noexpand")
    [[ -z "$cpu_list" ]] || scope_args+=(--property="AllowedCPUs=${cpu_list}")
    # Le timeout/stop du service horaire doit aussi arrêter sa scope enfant.
    if [[ "$(cat /proc/self/cgroup)" == *"/pz-backup.service" ]]; then
        scope_args+=(--property=BindsTo=pz-backup.service)
    fi
    echo "BACKUP_CPU_QUOTA ${cpu_quota}% (serveur ${state_value:-unknown}, scope ${cpu_scope})"
    PZ_BACKUP_CPU_SCOPED=1 PZ_BACKUP_CPU_PIN_LIST="$cpu_list" systemd-run "${scope_args[@]}" \
        nice -n 19 bash "${SCRIPT_DIR}/dataBackup.sh" "$@" &
    cpu_scope_pid=$!
    stop_cpu_scope() {
        systemctl --user stop "$cpu_scope" 2>/dev/null || true
        kill -TERM "$cpu_scope_pid" 2>/dev/null || true
        wait "$cpu_scope_pid" 2>/dev/null || true
        exit 143
    }
    trap stop_cpu_scope INT TERM
    scope_status=0
    wait "$cpu_scope_pid" || scope_status=$?
    # Le 15/10/2026, le refus cpuset n'apparaissait que dans la scope :
    # le journal du service horaire ne donnait aucune piste sur la cause.
    if (( scope_status != 0 )); then
        echo "BACKUP_SCOPE_FAILED ${cpu_scope} status=${scope_status} CPUs=${cpu_list:-parent} — consulter journalctl --user -u ${cpu_scope}" >&2
    fi
    exit "$scope_status"
fi

# cpuset peut retomber silencieusement sur les CPU du parent si tous les CPU
# demandés sont exclus par une limite supérieure. Refuser cette fausse isolation.
if [[ -n "${PZ_BACKUP_CPU_PIN_LIST:-}" ]]; then
    taskset --pid --cpu-list "$PZ_BACKUP_CPU_PIN_LIST" "$$" >/dev/null \
        || die "CPU réservés au backup indisponibles (${PZ_BACKUP_CPU_PIN_LIST}) — copie refusée."
fi

# Verrou d'instance unique. Un run peut durer longtemps (le prune GFS d'un gros
# backlog de snapshots hardlinkés se compte en dizaines de minutes/heures), donc
# le timer horaire pourrait relancer un backup alors que le précédent tourne
# encore — ou un lancement manuel se superposer. flock non-bloquant : si un backup
# tient déjà le verrou, on skippe proprement ce run (exit 0) au lieu de paralléliser
# deux rsync/rm sur le même arbre. Le verrou est tenu jusqu'à la fin du script ;
# libéré automatiquement par le noyau si le process est tué (timeout systemd inclus).
# Chemin en répertoire privé (constat de sécurité, 10/2026 : le /tmp prévisible
# laissait un tiers local supprimer les backups par flock adverse ou pré-création
# hostile). Même motif que le marqueur heapcheck.
BACKUP_LOCK_FILE="$(private_state_path "backup.lock")" \
    || die "BACKUP_REQUIRED_LOCKED répertoire d'état privé indisponible — snapshot annulé (fail-closed)."
readonly BACKUP_LOCK_FILE
BACKUP_LOCK_FD=""
if ! try_lock "${BACKUP_LOCK_FILE}" BACKUP_LOCK_FD; then
    # C1 : message structuré (un exit 0 muet se lisait comme un succès).
    # C2 : en --required, un backup concurrent échoue fail-closed (exit 1 +
    # BACKUP_REQUIRED_LOCKED) ; sinon le run est sauté (exit 0 + BACKUP_SKIPPED_LOCK).
    if [[ "$REQUIRED" == "1" ]]; then
        echo "BACKUP_REQUIRED_LOCKED ${BACKUP_LOCK_FILE} — snapshot exigé mais un backup est déjà en cours."
        exit 1
    fi
    echo "BACKUP_SKIPPED_LOCK ${BACKUP_LOCK_FILE} — run ignoré (un backup est déjà en cours)."
    exit 0
fi

CONSISTENCY_BEFORE="$(python3 "${SCRIPT_DIR}/../lib/snapshot_consistency.py" probe --unit "$PZ_SERVICE_NAME")" \
    || die "État de sauvegarde impossible à observer."
if [[ "$CONSISTENT" == 1 ]]; then
    python3 - "$CONSISTENCY_BEFORE" <<'PYSTOP'
import json,sys
s=json.loads(sys.argv[1])
if not (s.get('ok') and s.get('LoadState')=='loaded' and s.get('ActiveState')=='inactive' and s.get('MainPID')=='0' and s.get('ControlPID')=='0'):
    raise SystemExit('Point de reprise cohérent : arrêt prouvé requis ; aucun arrêt automatique.')
PYSTOP
fi

# Un FIFO peut exister sans JVM : écrire dedans activerait zomboid.socket
# pendant que ce backup détient WORLD, sans broker de démarrage. Exiger une
# JVM en cours et revérifier après le préavis, sans utiliser le seul FIFO.
backup_server_running() {
    local properties key value loaded="" active="" sub="" main="" control=""
    properties="$(systemctl --user show "${PZ_SERVICE_NAME}" \
        -p LoadState -p ActiveState -p SubState -p MainPID -p ControlPID 2>/dev/null)" || return 1
    while IFS='=' read -r key value; do
        case "$key" in
            LoadState) loaded="$value" ;;
            ActiveState) active="$value" ;;
            SubState) sub="$value" ;;
            MainPID) main="$value" ;;
            ControlPID) control="$value" ;;
        esac
    done <<< "$properties"
    [[ "$loaded" == loaded && "$active" == active && "$sub" == running \
        && "$main" =~ ^[1-9][0-9]*$ && "$control" == 0 ]]
}

# Sans ce save, la copie part quand même : une copie ancienne vaut mieux que rien.
save_not_sent() {
    echo "BACKUP_SAVE_SKIPPED — $1"
    notify "Commande save non envoyée au serveur avant la sauvegarde : la copie continue, mais le monde copié peut dater du dernier save réussi."
}

# Trigger in-game save if server is running (sauté en --snapshot-only et
# --consistent : ce dernier exige le serveur arrêté et ne doit jamais écrire au
# FIFO, même si le socket systemd existe et pourrait activer le service).
#
# ⚠ NE PAS SUPPRIMER CE SAVE. Depuis le 2026-08-16, `SaveWorldEveryMinutes=0`
# dans servertest.ini : le serveur n'écrit plus le monde périodiquement de
# lui-même, ce `save` horaire est donc la SEULE sauvegarde sur disque entre deux
# arrêts propres. Le retirer ferait perdre tout le monde depuis le démarrage au
# prochain gel dur de la box / OOM heap (mort non propre = pas d'ExecStop).
# Pourquoi 0 : chaque save fige la boucle principale (`ServerMap.SaveAll` est
# synchrone) et PZ met alors les clients en pause au-delà de 600 ms
# (« Pausing clients because saving is taking longer than 600ms » dans le log)
# -> micro-lag ressenti par tous les joueurs. À 5 min c'était 12 saves/heure ;
# à 0 il n'en reste qu'un (celui-ci), au prix d'un RPO d'une heure — assouplir
# le RPO était une décision admin explicite.
if [[ "$SNAPSHOT_ONLY" == "1" || "$CONSISTENT" == "1" ]] || ! backup_server_running; then
    :
elif [[ ! -p "${PZ_CONTROL_PIPE}" ]]; then
    save_not_sent "serveur en marche mais FIFO de contrôle absent."
else
    # Préavis joueurs : le gel étant inévitable, on l'annonce pour qu'il soit
    # attendu plutôt que subi (0 = pas de préavis ni d'attente). On écrit
    # directement dans le FIFO comme pour le `save` ci-dessous, sans passer par
    # sendCommand.sh : celui-ci rescrape journald pour récupérer la sortie de la
    # commande, ce qui coûte plusieurs secondes ici pour rien.
    #
    # UN SEUL message, EN JEU UNIQUEMENT : pas de send_discord (contrairement à
    # pz.sh, qui double ses avertissements sur le webhook) — une notification
    # Discord toutes les heures pour un gel d'une seconde serait du bruit. Et pas
    # de marqueur au déclenchement non plus : le préavis suffit.
    #
    # Gabarit repris de warn_players() dans core/pz.sh pour rester cohérent avec
    # les avertissements d'arrêt/redémarrage : « ATTENTION : <ACTION> DANS
    # <durée> ! » en majuscules. Le délai est interpolé pour que le texte suive
    # BACKUP_WARN_DELAY au lieu de mentir si on le change.
    warn_delay="${BACKUP_WARN_DELAY:-10}"
    if (( warn_delay > 0 )); then
        warn_msg="ATTENTION : SAUVEGARDE DANS ${warn_delay} SECONDES !"
        # Message passé en ARGUMENT, jamais interpolé dans la chaîne `bash -c` :
        # ça met le quoting à l'abri quel que soit le texte (une apostrophe dans
        # le message casserait la chaîne mono-quotée).
        if ! timeout 10 bash -c 'printf "servermsg \"%s\"\n" "$1" > "$2"' _ "$warn_msg" "${PZ_CONTROL_PIPE}" 2>/dev/null; then
            echo "Warning: préavis joueurs non envoyé (pipe timeout ou serveur muet) — on sauvegarde quand même."
        fi
        sleep "$warn_delay"
    fi

    if ! backup_server_running; then
        save_not_sent "JVM absente ou état indéterminé après le préavis ; aucune écriture FIFO."
    elif timeout 10 bash -c 'printf "%s\n" save > "$1"' _ "$PZ_CONTROL_PIPE" 2>/dev/null; then
        sleep 60
    else
        save_not_sent "écriture FIFO impossible (délai dépassé ou serveur muet)."
    fi
fi

readonly TIMESTAMP=$(date +"%Y-%m-%d_%Hh%Mm%Ss")
readonly BACKUP_PATH="${BACKUP_DIR}/backup_${TIMESTAMP}"

# C2 : staging atomique — rsync n'écrit JAMAIS dans la destination finale.
# On remplit ${BACKUP_PATH}.tmp, on valide, puis `mv -T tmp final` (atomique :
# le final n'existe que complet, jamais partiel). Le trap nettoie le staging
# sur tout échec / interruption (EXIT/INT/TERM). latest suit le même schéma
# (lien tmp + mv atomique, jamais de rm -rf sur latest).
readonly STAGING_PATH="${BACKUP_PATH}.tmp"
readonly LATEST_TMP="${BACKUP_LATEST_LINK}.tmp.$$"
cleanup_staging() {
    rm -rf -- "${STAGING_PATH}" "${LATEST_TMP}" 2>/dev/null || true
}
trap cleanup_staging EXIT
trap 'cleanup_staging; exit 143' INT TERM
# Staging résiduel d'un run tué : on repart de propre (jamais de fusion).
rm -rf -- "${STAGING_PATH}" "${LATEST_TMP}" 2>/dev/null || true
# Orphelins d'un run tué -9 / panne (autre timestamp) : sous verrou backup, aucun
# écrivain concurrent, et ces .tmp ne sont jamais des finals (prune les ignore).
rm -rf -- "${BACKUP_DIR}"/backup_*.tmp "${BACKUP_LATEST_LINK}".tmp.* 2>/dev/null || true

echo "Backing up to ${BACKUP_PATH} (staging ${STAGING_PATH})..."

rsync_opts=(-a --delete --partial)
[[ -d "${BACKUP_LATEST_LINK}" ]] && rsync_opts+=(--link-dest="${BACKUP_LATEST_LINK}")

cd "${PZ_SOURCE_DIR}"

# Build list of directories to backup (skip missing ones)
backup_dirs=()
for dir in Saves db Server Lua; do
    [[ -d "$dir" ]] && backup_dirs+=("$dir")
done

if [[ ${#backup_dirs[@]} -eq 0 ]]; then
    echo "Error: No directories to backup in ${PZ_SOURCE_DIR}"
    exit 1
fi

# rsync est bridé en CPU (systemd CPUQuota) : il peut donc être plus lent, et un
# aléa I/O transitoire ne doit pas perdre le snapshot. On retente jusqu'à 3 fois ;
# --partial (dans rsync_opts) conserve les fichiers déjà transférés d'une tentative
# à l'autre, donc une reprise ne recopie que ce qui manque.
# C2 : codes rsync stricts — 0 = succès ; 24 (fichiers disparus, monde vivant)
# accepté UNIQUEMENT en mode normal (timer horaire tolérant) ; en --required /
# --snapshot-only (filet de sécurité avant opération destructrice) il est refusé ;
# 23 (transfert partiel) TOUJOURS échec. Les 23/24 ne se retentent pas (le fichier
# a disparu à la source) ; les autres codes retentent. RSYNC_RETRY_DELAY surcharge
# le délai (tests).
readonly RSYNC_MAX_ATTEMPTS=3
readonly RSYNC_RETRY_DELAY="${RSYNC_RETRY_DELAY:-5}"
# Mode safety : snapshot exigé exact (avant purge/wipe...) -> aucune tolérance.
STRICT=0
if [[ "$REQUIRED" == "1" || "$SNAPSHOT_ONLY" == "1" ]]; then
    STRICT=1
fi
rsync_status=0
for (( attempt = 1; attempt <= RSYNC_MAX_ATTEMPTS; attempt++ )); do
    rsync_status=0
    rsync "${rsync_opts[@]}" --relative "${backup_dirs[@]}" "${STAGING_PATH}" || rsync_status=$?

    if (( rsync_status == 0 )); then
        break
    fi
    # 24 toléré seulement en mode normal : monde vivant, fichier consolidé
    # entre le listage et la copie — bénin, pas réparable par reprise.
    if (( rsync_status == 24 && STRICT == 0 )); then
        break
    fi
    # 23 toujours échec, 24 en safety toujours échec : pas de reprise utile.
    if (( rsync_status == 23 || rsync_status == 24 )); then
        break
    fi

    echo "Warning: rsync a échoué (code ${rsync_status}), nouvelle tentative ${attempt}/${RSYNC_MAX_ATTEMPTS} dans ${RSYNC_RETRY_DELAY}s..."
    sleep "${RSYNC_RETRY_DELAY}"
done

if (( rsync_status == 24 && STRICT == 0 )); then
    echo "Warning: rsync a ignoré des fichiers disparus pendant la copie (code 24) — normal sur un monde en cours, snapshot conservé."
elif (( rsync_status != 0 )); then
    die "rsync a échoué après ${RSYNC_MAX_ATTEMPTS} tentatives (code ${rsync_status})."
fi

# Validation du staging AVANT publication : au moins un dir Saves/db/Server.
if [[ ! -d "${STAGING_PATH}/Saves" && ! -d "${STAGING_PATH}/db" && ! -d "${STAGING_PATH}/Server" ]]; then
    die "Backup invalide dans ${STAGING_PATH} : aucun répertoire Saves/db/Server — rien n'est publié."
fi
# La source a pu perdre son monde pendant la copie.
require_known_world "$STAGING_PATH" || refuse_missing_world

consistency_args=()
[[ "$CONSISTENT" != 1 ]] || consistency_args+=(--required)
consistency="$(python3 "${SCRIPT_DIR}/../lib/snapshot_consistency.py" write --unit "$PZ_SERVICE_NAME" \
    --root "$STAGING_PATH" --before "$CONSISTENCY_BEFORE" "${consistency_args[@]}")" \
    || die "Cohérence du point de reprise non prouvée — rien n'est publié."
echo "BACKUP_CONSISTENCY $consistency"
[[ "$consistency" == stopped ]] || echo "Sauvegarde à chaud : cohérence applicative non garantie."

# Sous Linux, sync -f attend l'écriture des données et métadonnées du système
# de fichiers contenant ce staging créé par rsync. Une seule barrière évite
# plus d'un million de fsync séquentiels, même pour les hardlinks inchangés.
# Toute erreur interdit la publication ; les renommages restent fsyncés après.
echo "BACKUP_SYNC_STARTED ${STAGING_PATH}"
sync_started=$SECONDS
# Conserver la validation des propriétaires et ancêtres avant publication,
# sans reparcourir le contenu du staging.
python3 "${SCRIPT_DIR}/../lib/world_transaction.py" sync --directory-only --world "$STAGING_PATH" \
    || die "Répertoire de staging non vérifié : rien n'est publié."
sync -f -- "$STAGING_PATH" \
    || die "Synchronisation durable du staging impossible : rien n'est publié."
echo "BACKUP_SYNC_COMPLETED $(( SECONDS - sync_started ))s"

# Publication atomique : le final n'apparaît que complet. Si la destination
# existe déjà (collision de timestamp), mv échoue et on refuse (fail-closed).
mv -T "${STAGING_PATH}" "${BACKUP_PATH}" || die "Impossible de publier ${STAGING_PATH} vers ${BACKUP_PATH}."
python3 "${SCRIPT_DIR}/../lib/world_transaction.py" sync --directory-only --world "$BACKUP_DIR" \
    || die "Publication du snapshot non durable : snapshot exigé refusé."

# latest atomique : lien tmp puis rename (jamais de rm -rf sur latest).
# Un répertoire RÉEL nommé latest = anomalie : on refuse sans rien supprimer.
if [[ -d "${BACKUP_LATEST_LINK}" && ! -L "${BACKUP_LATEST_LINK}" ]]; then
    die "Refuse de toucher ${BACKUP_LATEST_LINK} : répertoire réel (pas un lien) — intervention manuelle requise."
fi
ln -sfnT "${BACKUP_PATH}" "${LATEST_TMP}" || die "Impossible de préparer le lien latest (${LATEST_TMP})."
mv -Tf "${LATEST_TMP}" "${BACKUP_LATEST_LINK}" || { rm -f -- "${LATEST_TMP}" 2>/dev/null || true; die "Impossible de basculer latest vers ${BACKUP_PATH}."; }
python3 "${SCRIPT_DIR}/../lib/world_transaction.py" sync --directory-only --world "$(dirname -- "$BACKUP_LATEST_LINK")" \
    || die "Publication de latest non durable : snapshot exigé refusé."

# Rétention grand-père/père/fils (GFS). Remplace l'ancienne rotation plate à N
# jours. Chaque snapshot étant complet et indépendant (hardlinks --link-dest),
# en supprimer un ne touche jamais les données des autres. On garde :
#   - une granularité HORAIRE sur les dernières BACKUP_GFS_HOURLY_HOURS heures ;
#   - 1 snapshot par fenêtre de 6 h jusqu'à BACKUP_GFS_SIXHOURLY_DAYS jours ;
#   - 1 snapshot par jour jusqu'à BACKUP_GFS_DAILY_DAYS jours ;
#   - au-delà : supprimé, SAUF le snapshot le plus récent qui contient un monde
#     et le plus récent qui contient une base, gardés quel que soit leur âge.
# On traite du plus récent au plus ancien et on garde le 1er de chaque bucket
# (= le plus récent de la fenêtre). BACKUP_PRUNE_DRY_RUN=1 => plan seul, sans rien
# supprimer (pour inspecter la rétention sur un serveur vivant).
prune_gfs() {
    # Forensic snapshots may continue during recovery; their retention must not
    # remove the snapshot named by an unfinished (or unreadable) journal.
    if ! python3 "${SCRIPT_DIR}/../lib/world_transaction.py" check --world "$PZ_SOURCE_DIR"; then
        echo "Rétention GFS différée : récupération du monde à vérifier."
        return 0
    fi
    local hourly_h="${BACKUP_GFS_HOURLY_HOURS}"
    local sixh_d="${BACKUP_GFS_SIXHOURLY_DAYS}"
    local daily_d="${BACKUP_GFS_DAILY_DAYS}"
    local dry="${BACKUP_PRUNE_DRY_RUN:-0}"
    # Plafond de suppressions par run (0 = illimité). Supprimer un snapshot hardlinké
    # = des centaines de milliers d'unlink() ; cela reste coûteux en métadonnées. On borne
    # donc chaque run pour réduire les timeouts, et un gros backlog s'écoule
    # progressivement sur plusieurs runs horaires.
    local max_delete="${BACKUP_PRUNE_MAX_DELETE:-0}"
    # Le nombre seul ne borne pas le temps : un lot de 15 gros arbres
    # peut dépasser le timeout horaire. Finir chaque suppression commencée,
    # puis laisser le surplus au passage suivant (constat du 11/10/2026).
    local max_seconds="${BACKUP_PRUNE_MAX_SECONDS:-600}"
    local prune_started=$SECONDS
    local now; now=$(date +%s)
    local -A seen_bucket=()
    local entries=() d name ts epoch
    for d in "${BACKUP_DIR}"/backup_*; do
        [[ -d "$d" ]] || continue
        name=$(basename "$d")
        # backup_2026-07-24_22h57m54s -> 2026-07-24 22:57:54
        ts=${name#backup_}
        ts=${ts/_/ }; ts=${ts/h/:}; ts=${ts/m/:}; ts=${ts%s}
        epoch=$(date -d "$ts" +%s 2>/dev/null) || continue
        entries+=("$epoch|$name")
    done
    (( ${#entries[@]} == 0 )) && return 0

    local sorted=() kept=0 dropped=0 e age bucket
    mapfile -t sorted < <(printf '%s\n' "${entries[@]}" | sort -t'|' -k1,1nr)
    local last_world="" last_db=""
    for e in "${sorted[@]}"; do
        name=${e#*|}
        [[ -n "$last_world" ]] || ! backup_has_world "${BACKUP_DIR}/${name}" || last_world="$name"
        [[ -n "$last_db" ]] || ! backup_has_db "${BACKUP_DIR}/${name}" || last_db="$name"
        [[ -z "$last_world" || -z "$last_db" ]] || break
    done
    for e in "${sorted[@]}"; do
        epoch=${e%%|*}; name=${e#*|}
        age=$(( now - epoch ))
        if (( age <= hourly_h * 3600 )); then
            kept=$(( kept + 1 )); continue
        elif (( age <= sixh_d * 86400 )); then
            bucket="6h_$(( epoch / 21600 ))"
        elif (( age <= daily_d * 86400 )); then
            bucket="d_$(( epoch / 86400 ))"
        else
            bucket="expired"
        fi
        if [[ "$bucket" != "expired" && -z "${seen_bucket[$bucket]:-}" ]]; then
            seen_bucket[$bucket]=1; kept=$(( kept + 1 )); continue
        fi
        if [[ "$name" == "$last_world" || "$name" == "$last_db" ]]; then
            kept=$(( kept + 1 )); continue
        fi
        if [[ "$dry" != "1" ]] && (( max_seconds > 0 && SECONDS - prune_started >= max_seconds )); then
            echo "Prune borné à ${max_seconds}s — surplus laissé au passage suivant."
            break
        fi
        dropped=$(( dropped + 1 ))
        if [[ "$dry" == "1" ]]; then
            echo "DRY-RUN prune: ${name}"
        else
            rm -rf -- "${BACKUP_DIR:?}/${name}"
        fi
        if (( max_delete > 0 && dropped >= max_delete )); then
            echo "Prune plafonné à ${max_delete} suppressions ce run — backlog restant traité aux runs suivants."
            break
        fi
    done
    echo "Rétention GFS : ${kept} gardés, ${dropped} supprimés ce run (${hourly_h}h horaires / ${sixh_d}j@6h / ${daily_d}j daily)."
}

if [[ "$SNAPSHOT_ONLY" == "1" ]]; then
    echo "Snapshot ponctuel créé (prune GFS laissé au timer horaire) : ${BACKUP_PATH}"
else
    prune_gfs
fi

total_count=$(find "${BACKUP_DIR}" -maxdepth 1 -type d -name "backup_*" | wc -l)
echo "Backup completed. Total: $total_count snapshots."
}

# Lire aussi l'appel ET exit dans un même bloc avant de lancer le travail :
# même si le fichier grandit, aucun octet de sa nouvelle fin n'est exécuté.
{
    backup_main "$@"
    exit $?
}
