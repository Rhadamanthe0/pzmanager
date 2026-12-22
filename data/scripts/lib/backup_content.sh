#!/bin/bash
# ------------------------------------------------------------------------------
# backup_content.sh - Présence du monde et de la base dans une arborescence
# ------------------------------------------------------------------------------
# À sourcer par dataBackup.sh et fullBackup.sh. RACINE est PZ_SOURCE_DIR, un
# staging ou un snapshot. Sans NOM, n'importe quel serveur compte.
# ------------------------------------------------------------------------------

# Usage: backup_has_world RACINE [NOM]
backup_has_world() {
    local dir="$1/Saves/Multiplayer" depth=2
    [[ -z "${2:-}" ]] || { dir+="/$2"; depth=1; }
    [[ -d "$dir" && -n "$(find "$dir" -mindepth "$depth" -type f -print -quit 2>/dev/null)" ]]
}

# Usage: backup_has_db RACINE [NOM]
backup_has_db() {
    if [[ -n "${2:-}" ]]; then
        [[ -f "$1/db/$2.db" && -s "$1/db/$2.db" ]]
    else
        [[ -d "$1/db" && -n "$(find "$1/db" -maxdepth 1 -type f -name '*.db' -size +0 -print -quit 2>/dev/null)" ]]
    fi
}

# Refuse RACINE si le monde ou la base de PZ_SERVER_NAME y manque alors qu'un
# snapshot local les contient. Un serveur neuf, sans monde connu, est accepté.
# Tous les snapshots comptent : `latest` peut déjà être une copie sans monde.
# Usage: require_known_world RACINE
require_known_world() {
    local check snapshot i
    local snapshots=("${BACKUP_DIR}"/backup_*)
    for check in backup_has_world backup_has_db; do
        "$check" "$1" "$PZ_SERVER_NAME" && continue
        # Du plus récent au plus ancien : le message nomme la copie à restaurer.
        for (( i = ${#snapshots[@]} - 1; i >= 0; i-- )); do
            snapshot="${snapshots[i]}"
            [[ "$snapshot" != *.tmp ]] || continue
            if "$check" "$snapshot" "$PZ_SERVER_NAME"; then
                echo "BACKUP_WORLD_MISSING ${1} — monde ou base de ${PZ_SERVER_NAME} absent, mais présent dans ${snapshot}." >&2
                return 1
            fi
        done
    done
}
