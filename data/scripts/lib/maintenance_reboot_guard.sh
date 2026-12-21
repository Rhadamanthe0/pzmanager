#!/usr/bin/env bash
# maintenance_reboot_guard.sh - ExecStopPost de pz-maintenance.service.
#
# Le redémarrage machine demandé a toujours lieu (référentiel §2,
# Maintenance). performFullMaintenance.sh inscrit l'INVOCATION_ID de l'unité
# dans le marqueur maint_reboot_owner_file dès qu'un `sudo /sbin/reboot` est
# accepté. Ce script couvre tous les autres échecs, par exemple :
#   - garde ExecStartPre refusé (budget pz.slice non validé) : systemd lance
#     ExecStopPost même quand le démarrage échoue ;
#   - .env absent ou invalide : source_env échoue avant toute maintenance ;
#   - processus tué (SIGKILL, OOM) : le filet EXIT ne tourne pas ;
#   - redémarrage refusé par sudo : seconde tentative après la reprise.
# Il ne fait aucun travail de maintenance : il attend seulement les verrous
# (délai de grâce partagé), puis lance `sudo /sbin/reboot`.
#
# Il ne fait rien dans les cas suivants :
#   - unité réussie ou script lancé hors systemd (SERVICE_RESULT absent) ;
#   - redémarrage déjà accepté pour cette invocation (marqueur) ;
#   - REBOOT_ON_MAINTENANCE=false : mode service seul, comportement inchangé.
#
# Ce script est placé dans lib/ exprès : le garde budget de common.sh ne
# couvre pas lib/. L'étendre à lib/*.sh ferait échouer ce script quand le
# budget est refusé, donc annulerait le redémarrage.
set -euo pipefail

readonly SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"

[[ -n "${SERVICE_RESULT:-}" && "${SERVICE_RESULT}" != success ]] || exit 0

source "${SCRIPT_DIR}/common.sh"
source "${SCRIPT_DIR}/maintenance_grace.sh"

if [[ -n "${INVOCATION_ID:-}" ]] \
    && [[ "$(cat "$(maint_reboot_owner_file)" 2>/dev/null || true)" == "$INVOCATION_ID" ]]; then
    exit 0
fi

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
