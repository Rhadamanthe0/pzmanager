#!/usr/bin/env bash
# maintenance_reboot_guard.sh - ExecStopPost de pz-maintenance.service.
#
# Le redémarrage machine demandé a toujours lieu (référentiel §2,
# Maintenance), sauf si le réglage de la mémoire partagée est refusé
# (décision 370) : alors la maintenance n'a pas lieu et la machine ne
# redémarre pas. performFullMaintenance.sh inscrit l'INVOCATION_ID de l'unité
# dans le marqueur maint_reboot_owner_file dès qu'un `sudo /sbin/reboot` est
# accepté. Ce script couvre tous les autres échecs, par exemple :
#   - .env absent ou invalide : source_env échoue avant toute maintenance ;
#   - processus tué (SIGKILL, OOM) : le filet EXIT ne tourne pas ;
#   - redémarrage refusé par sudo : seconde tentative après la reprise.
# Il ne fait aucun travail de maintenance : il attend seulement les verrous
# (délai de grâce partagé), puis lance `sudo /sbin/reboot`.
#
# Aucun redémarrage dans les cas suivants :
#   - unité réussie ou script lancé hors systemd (SERVICE_RESULT absent) ;
#   - redémarrage déjà accepté pour cette invocation (marqueur) ;
#   - budget mémoire partagée refusé au nouveau contrôle (décision 370) :
#     ligne fixe au journal, ni attente de verrou ni redémarrage ;
#   - REBOOT_ON_MAINTENANCE=false : mode service seul, comportement inchangé.
#
# Ce script est placé dans lib/ exprès : le garde budget de common.sh ne
# couvre pas lib/. Le sourçage de common.sh ne doit pas quitter avant que
# le contrôle explicite ci-dessous ait pu journaliser un refus de budget.
set -euo pipefail

readonly SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"

[[ -n "${SERVICE_RESULT:-}" && "${SERVICE_RESULT}" != success ]] || exit 0

source "${SCRIPT_DIR}/common.sh"
source "${SCRIPT_DIR}/maintenance_grace.sh"

if [[ -n "${INVOCATION_ID:-}" ]] \
    && [[ "$(cat "$(maint_reboot_owner_file)" 2>/dev/null || true)" == "$INVOCATION_ID" ]]; then
    exit 0
fi

# Décision 370 (référentiel §2, Maintenance) : si le réglage de la mémoire
# partagée est refusé, la maintenance n'a pas lieu et la machine ne
# redémarre pas. systemd lance ce script dans l'unité, donc dans le même
# cgroup pz.slice que l'ExecStartPre : refaire le contrôle réel donne le
# même verdict que celui qui a refusé le démarrage, à réglage inchangé
# depuis l'ExecStartPre. Ce contrôle précède la
# lecture du mode : la ligne est écrite dans les deux modes, puisque la
# maintenance n'a pas eu lieu dans aucun des deux.
# Contrat de journal : la ligne de refus commence par le préfixe fixe ASCII
# « Maintenance PZ non faite : budget memoire partage pz.slice refuse, pas
# de redemarrage machine », suivi de « — » et de la raison du refus. La
# surveillance de journal de rhada-server reconnaît ce préfixe : ne pas le
# changer sans changer cette surveillance. Aucun notify dans ce cas :
# sendDiscord.sh est bloqué par le même garde budget.
# Sortie 0 : le refus est déjà porté par l'unité en échec et par cette ligne
# de journal ; un échec de l'ExecStopPost n'ajouterait aucune action possible.
# Seul un verdict du contrôle ouvre cette branche : code retour 1 ET première
# ligne de stderr commençant par « Budget partagé PZ refusé : », le message
# émis par shared_memory_budget.py. Tout autre échec du contrôle (traceback,
# fichier ou interpréteur absent) n'est pas un refus du réglage : il est
# journalisé sans le préfixe fixe, puis le chemin normal suit (lecture du
# mode, attente des verrous, redémarrage si le mode le prévoit).
budget_rc=0
budget_refusal="$(python3 "${SCRIPT_DIR}/shared_memory_budget.py" check 2>&1 >/dev/null)" || budget_rc=$?
budget_first_line="$(printf '%s' "${budget_refusal}" | head -n 1)"
if [[ $budget_rc == 1 && "${budget_first_line}" == "Budget partagé PZ refusé : "* ]]; then
    log "Maintenance PZ non faite : budget memoire partage pz.slice refuse, pas de redemarrage machine — ${budget_first_line}" || true
    exit 0
elif [[ $budget_rc != 0 ]]; then
    if [[ -n "${budget_first_line}" ]]; then
        log "ERREUR: contrôle budget mémoire partagée sans verdict (code retour ${budget_rc}) — ${budget_first_line}" || true
    else
        log "ERREUR: contrôle budget mémoire partagée sans verdict (code retour ${budget_rc}), sans sortie d'erreur." || true
    fi
fi
unset budget_rc budget_refusal budget_first_line

# Mode lu dans un sous-shell : un .env absent ou invalide fait sortir
# source_env (exit 1). Il ne doit pas annuler le redémarrage (défaut : true).
mode="$( (source_env --read-only >/dev/null; printf '%s' "${REBOOT_ON_MAINTENANCE:-true}") )" || mode=true
[[ "$mode" == true ]] || exit 0

log "ERREUR: maintenance en échec sans redémarrage accepté (résultat systemd : ${SERVICE_RESULT}) — redémarrage machine maintenu." || true
# Best effort : si le budget pz.slice est refusé, sendDiscord.sh refuse aussi
# de s'exécuter (même garde) ; restent ce journal et l'unité en échec.
notify "Maintenance non faite (résultat systemd : ${SERVICE_RESULT}) — redémarrage machine quand même." || true
if ! maint_wait_locks; then
    log "Verrou toujours occupé après ${MAINT_REBOOT_GRACE_SECONDS} s : redémarrage machine." || true
    notify "Délai de grâce écoulé : l'opération en cours est coupée par le redémarrage machine." || true
fi
if ! sudo /sbin/reboot; then
    log "ERREUR: redémarrage machine refusé après l'échec de la maintenance." || true
    notify "Redémarrage machine refusé après l'échec de la maintenance — intervention manuelle requise." || true
    exit 1
fi
maint_progress_clear
