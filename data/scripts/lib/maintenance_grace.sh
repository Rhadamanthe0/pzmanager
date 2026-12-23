#!/usr/bin/env bash
# maintenance_grace.sh - Délai de grâce du redémarrage machine de maintenance.
# Sourcé après common.sh par admin/performFullMaintenance.sh et par
# lib/maintenance_reboot_guard.sh : un verrou occupé reporte le redémarrage
# demandé, au plus MAINT_REBOOT_GRACE_SECONDS, sans jamais l'annuler.
# Porte aussi le fichier « maintenance en cours ».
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

# Fichier « maintenance en cours » (référentiel §3) : sa présence seule dit
# qu'une maintenance a pu laisser le jeu arrêté. Son contenu, le nom de
# l'étape, sert seulement au message.
maint_progress_file() { private_state_path maintenance.in_progress; }

maint_progress_set() {
    local file
    file="$(maint_progress_file)" && printf '%s\n' "$1" > "$file" || return 1
    log "Étape maintenance : $1" || true
}

# Ne renvoie jamais d'échec : un fichier resté en place provoque au pire une
# relance du jeu au début de la maintenance suivante.
maint_progress_clear() {
    local file
    if ! { file="$(maint_progress_file)" && rm -f -- "$file"; }; then
        log "AVERTISSEMENT: fichier « maintenance en cours » non retiré." || true
    fi
    return 0
}

# Marqueur de prise en charge du redémarrage, lu par l'ExecStopPost
# (lib/maintenance_reboot_guard.sh). Il vit dans le runtime : un redémarrage
# l'efface.
maint_reboot_owner_file() {
    printf '%s\n' "${XDG_RUNTIME_DIR:-/run/user/$(id -u)}/pzmanager/maintenance.reboot_owner"
}

# La maintenance l'appelle dès qu'un `sudo /sbin/reboot` est accepté.
# Retire le fichier « maintenance en cours » : le démarrage de la machine
# relance le jeu. Inscrit l'INVOCATION_ID de l'unité : l'ExecStopPost ne
# redemande pas ce redémarrage. Écrit seulement à l'acceptation : un SIGKILL
# plus tôt laisse l'ExecStopPost redémarrer.
# Hors systemd, rien à inscrire. Un échec d'écriture laisse l'ExecStopPost
# redémarrer : au pire, une seconde demande de redémarrage. Ne renvoie
# jamais d'échec.
maint_claim_reboot() {
    maint_progress_clear
    [[ -n "${INVOCATION_ID:-}" ]] || return 0
    local owner
    owner="$(maint_reboot_owner_file)"
    if ! { mkdir -p "${owner%/*}" && printf '%s\n' "$INVOCATION_ID" > "$owner"; } 2>/dev/null; then
        log "AVERTISSEMENT: marqueur de redémarrage non écrit : ${owner}." || true
    fi
    return 0
}
