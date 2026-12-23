#!/usr/bin/env bash
# install_common.sh - Fonctions partagées par setupSystem.sh et
# configurationInitiale.sh. L'appelant définit SCRIPT_DIR, PZ_USER et PZ_HOME.

# Toute écriture du home s'effectue avec les droits du manager : même un
# remplacement concurrent par un lien ne donne aucun droit sur une cible root.
# Après le premier changement d'UID, exécuter directement : sudo fermerait
# les descripteurs WORLD/SERVERCTL hérités par les helpers et leurs descendants.
as_manager() {
    if [[ "$(id -un)" == "$PZ_USER" ]]; then "$@"; else sudo -u "$PZ_USER" "$@"; fi
}

# Régénère le sudoers depuis le template. Destination surchargeable
# (PZ_SUDOERS_DEST) pour les tests.
install_sudoers() {
    # SCRIPT_DIR = data/scripts/install -> les templates sont sous data/setupTemplates
    local templates_dir="${SCRIPT_DIR}/../../setupTemplates"
    local template="${templates_dir}/pzuser-sudoers"
    local dest="${PZ_SUDOERS_DEST:-/etc/sudoers.d/${PZ_USER}}"

    if [[ ! -f "$template" ]]; then
        echo "[ERROR] Template sudoers introuvable: $template" >&2
        return 1
    fi

    # Temporaire privé sur le même FS : validation et permissions précèdent la
    # publication atomique, sans altérer le sudoers précédent en cas d'échec.
    local staged
    staged="$(mktemp "$(dirname "$dest")/.${PZ_USER}-sudoers.XXXXXX")" || return 1
    # shellcheck disable=SC2064
    trap "rm -f '${staged}'" RETURN
    sed -e "s|__PZ_USER__|${PZ_USER}|g" -e "s|__PZ_HOME__|${PZ_HOME}|g" "$template" > "$staged" || return 1

    if visudo -cf "$staged"; then
        chown root:root -- "$staged" || return 1
        chmod 440 -- "$staged" || return 1
        mv -fT -- "$staged" "$dest" || return 1
        echo "[INFO] Sudoers installé: $dest"
    else
        echo "[ERROR] Fichier sudoers invalide, installation annulée" >&2
        return 1
    fi
}
