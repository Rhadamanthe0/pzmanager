#!/usr/bin/env bash
# maintenance_budget_reboot.sh - ExecStopPost de pz-maintenance.service.
#
# Le garde ExecStartPre (shared_memory_budget.py check) refuse de lancer la
# maintenance hors budget pz.slice validé. Ce refus ne doit pas annuler le
# redémarrage machine demandé (référentiel §2, Maintenance). systemd lance
# ExecStopPost même quand le démarrage a échoué ; ce script redémarre alors
# la machine. Il ne fait aucun travail de maintenance : il attend seulement
# les verrous (délai de grâce partagé), puis lance `sudo /sbin/reboot`.
#
# Il ne fait rien dans les cas suivants :
#   - unité réussie ou script lancé hors systemd (SERVICE_RESULT absent) ;
#   - budget accepté : la maintenance a tourné et a traité elle-même le
#     redémarrage, y compris après un échec (filet EXIT) ;
#   - REBOOT_ON_MAINTENANCE=false : mode service seul, comportement inchangé.
set -euo pipefail

readonly SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"

[[ -n "${SERVICE_RESULT:-}" && "${SERVICE_RESULT}" != success ]] || exit 0
python3 "${SCRIPT_DIR}/shared_memory_budget.py" check && exit 0

source "${SCRIPT_DIR}/common.sh"
source_env --read-only
[[ "${REBOOT_ON_MAINTENANCE:-true}" == true ]] || exit 0
source "${SCRIPT_DIR}/maintenance_grace.sh"

log "ERREUR: budget pz.slice refusé — maintenance non faite, redémarrage machine maintenu." || true
# Best effort : l'envoi Discord passe lui aussi par le garde budget.
notify "Maintenance non faite : budget mémoire pz.slice refusé — redémarrage machine quand même." || true
if ! maint_wait_locks; then
    log "Verrou toujours occupé après ${MAINT_REBOOT_GRACE_SECONDS} s : redémarrage machine." || true
fi
if ! sudo /sbin/reboot; then
    log "ERREUR: redémarrage machine refusé après refus du budget pz.slice." || true
    notify "Redémarrage machine refusé après refus du budget pz.slice — intervention manuelle requise." || true
    exit 1
fi
