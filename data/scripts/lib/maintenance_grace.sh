#!/usr/bin/env bash
# maintenance_grace.sh - Délai de grâce du redémarrage machine de maintenance.
# Sourcé après common.sh par admin/performFullMaintenance.sh et par
# lib/maintenance_budget_reboot.sh : un verrou occupé reporte le redémarrage
# demandé, au plus MAINT_REBOOT_GRACE_SECONDS, sans jamais l'annuler.
# Délai de grâce du redémarrage machine : 30 minutes (décision du directeur).
# PZ_MAINT_REBOOT_GRACE_SECONDS peut seulement le raccourcir (tests).
MAINT_REBOOT_GRACE_SECONDS=1800
if [[ "${PZ_MAINT_REBOOT_GRACE_SECONDS:-}" =~ ^[0-9]{1,4}$ ]] \
    && (( 10#$PZ_MAINT_REBOOT_GRACE_SECONDS < MAINT_REBOOT_GRACE_SECONDS )); then
    MAINT_REBOOT_GRACE_SECONDS=$(( 10#$PZ_MAINT_REBOOT_GRACE_SECONDS ))
fi
readonly MAINT_REBOOT_GRACE_SECONDS
readonly MAINT_LOCK_POLL_SECONDS=5

# Prend le verrou monde puis celui de maintenance (ordre C1), sans attendre.
# Retour 1, sans verrou détenu, si l'un des deux est occupé.
maint_try_locks() {
    acquire_world_lock --try || return 1
    if ! try_acquire_maintenance_lock; then
        release_world_lock
        return 1
    fi
}

# Attend les verrous au plus MAINT_REBOOT_GRACE_SECONDS. Retour 1 à l'échéance.
maint_wait_locks() {
    local deadline=$(( SECONDS + MAINT_REBOOT_GRACE_SECONDS )) left announced=false
    while ! maint_try_locks; do
        left=$(( deadline - SECONDS ))
        (( left > 0 )) || return 1
        if [[ "$announced" != true ]]; then
            log "Opération monde ou maintenance en cours : maintenance reportée (${MAINT_REBOOT_GRACE_SECONDS} s au plus)."
            announced=true
        fi
        sleep $(( left < MAINT_LOCK_POLL_SECONDS ? left : MAINT_LOCK_POLL_SECONDS ))
    done
}
