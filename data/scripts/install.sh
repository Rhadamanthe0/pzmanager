#!/bin/bash
# ------------------------------------------------------------------------------
# pzmanager - One-line installer
# ------------------------------------------------------------------------------
# Usage: curl -fsSL https://raw.githubusercontent.com/Rhadamanthe0/pzmanager/main/data/scripts/install.sh | sudo bash
# Usage: curl -fsSL ... | sudo PZ_USER=pzuser42 bash
# Installation existante (root) : bash install.sh --existing <commit 40 hexadécimaux>
#   Récupérer d'abord install.sh hors du home du compte, à ce même commit :
#   curl -fsSL https://raw.githubusercontent.com/Rhadamanthe0/pzmanager/<commit>/data/scripts/install.sh -o /root/pzmanager-install.sh
#   sudo PZ_USER=pzuser42 bash /root/pzmanager-install.sh --existing <commit>
#
# Requirements: Debian/Ubuntu, root access, git, curl
# ------------------------------------------------------------------------------

set -euo pipefail

readonly REPO_URL="https://github.com/Rhadamanthe0/pzmanager.git"
readonly PZ_USER="${PZ_USER:-pzuser}"
readonly PZ_HOME="/home/${PZ_USER}"
readonly INSTALL_DIR="${PZ_HOME}/pzmanager"
TMP_DIR=""
# C15 : helpers root exécutés depuis un arbre root-owned (plus depuis
# INSTALL_DIR chown PZ_USER). Renseigné par stage_root_helpers.
readonly LIBEXEC_DIR="${PZ_LIBEXEC_DIR:-/usr/local/libexec/pzmanager}"
STAGED_ROOT_HELPERS=""
# Mode --existing : commit (40 hex, minuscules) et Java lus dans le .env du
# compte par parsing déclaratif (jamais d'exécution de ce .env en root).
EXISTING_COMMIT=""
EXISTING_JAVA_VERSION=""
EXISTING_JDK_SOURCE=""

# Colors
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m'

log()   { echo -e "${GREEN}[pzmanager]${NC} $*"; }
warn()  { echo -e "${YELLOW}[pzmanager]${NC} $*"; }
error() { echo -e "${RED}[pzmanager]${NC} $*" >&2; exit 1; }

check_root() {
    [[ $EUID -eq 0 ]] || error "This script must be run as root (use sudo)"
}

validate_pz_user() {
    # PZ_USER vient de l'environnement (sudo PZ_USER=...) et alimente des chemins
    # et un sed sans échappement : refuse toute valeur hors regex avant usage.
    [[ "${PZ_USER}" =~ ^[a-z_][a-z0-9_-]{0,31}$ ]] || error "Invalid PZ_USER '${PZ_USER}' (attendu ^[a-z_][a-z0-9_-]{0,31}$)"
}

parse_install_args() {
    EXISTING_COMMIT=""
    while (( $# > 0 )); do
        case "$1" in
            --existing)
                [[ $# -ge 2 ]] \
                    || error "Option --existing : identifiant complet de commit requis (40 caractères hexadécimaux) ; aucun changement effectué."
                [[ "$2" =~ ^[0-9a-fA-F]{40}$ ]] \
                    || error "Commit invalide pour --existing : '${2}' (40 caractères hexadécimaux requis) ; aucun changement effectué."
                EXISTING_COMMIT="$(printf '%s' "$2" | tr '[:upper:]' '[:lower:]')"
                shift 2
                ;;
            *)
                error "Argument inconnu : $1. Usage : install.sh [--existing <commit 40 hexadécimaux>]"
                ;;
        esac
    done
}

check_install_destination() {
    [[ ! -e "$INSTALL_DIR" && ! -L "$INSTALL_DIR" ]] \
        || error "Installation déjà présente : ${INSTALL_DIR}. Sans --existing, aucun changement n'est effectué. Sur une installation existante, relancer l'installateur en root avec --existing <commit 40 hexadécimaux> (voir docs/TROUBLESHOOTING.md), ou utiliser pzm install zomboid depuis cette installation."
}

# Installation existante : le dossier doit exister, être un vrai répertoire
# (jamais un lien), ne pas appartenir à root, et contenir le .env lu plus bas.
check_existing_destination() {
    [[ -d "$INSTALL_DIR" && ! -L "$INSTALL_DIR" ]] \
        || error "Installation existante introuvable ou non conforme : ${INSTALL_DIR} (répertoire requis, lien symbolique refusé) ; aucun changement effectué."
    [[ "$(stat -c %u "$INSTALL_DIR")" != 0 ]] \
        || error "Dossier d'installation appartenant à root refusé : ${INSTALL_DIR} ; aucun changement effectué."
    [[ -f "${INSTALL_DIR}/.env" && ! -L "${INSTALL_DIR}/.env" ]] \
        || error ".env introuvable ou symbolique sur l'installation existante : ${INSTALL_DIR}/.env ; aucun changement effectué."
}

check_os() {
    if [[ ! -f /etc/debian_version ]]; then
        error "This script only supports Debian/Ubuntu"
    fi
    log "OS: $(. /etc/os-release && echo "${PRETTY_NAME}")"
}

check_dependencies() {
    for cmd in git curl; do
        if ! command -v "$cmd" &>/dev/null; then
            log "Installing $cmd..."
            apt-get update -qq && apt-get install -y -qq "$cmd"
        fi
    done
}

# Mode --existing : aucune écriture système avant la vérification du commit.
# git doit déjà être présent (refus clair sinon) ; curl n'est jamais exigé.
check_dependencies_existing() {
    command -v git &>/dev/null \
        || error "git introuvable : installer git en root (apt-get install git), puis relancer install.sh --existing <commit> ; aucun changement effectué."
}

clone_repo() {
    log "Cloning pzmanager..."
    TMP_DIR="$(mktemp -d /tmp/pzmanager-install-XXXXXXXX)"
    trap '[[ -z "$TMP_DIR" || ! -d "$TMP_DIR" ]] || rm -rf -- "$TMP_DIR"' EXIT
    git clone --depth 1 "${REPO_URL}" "${TMP_DIR}"
}

# Clone complet (pas --depth) dans un dossier privé root : seul endroit d'où
# proviennent les scripts exécutés ou copiés en mode --existing. Aucun fichier
# du dossier du compte n'est cloné, copié ni exécuté (lecture .env exceptée).
clone_existing_repo() {
    log "Cloning pzmanager (commit ${EXISTING_COMMIT})..."
    TMP_DIR="$(mktemp -d /tmp/pzmanager-install-XXXXXXXX)"
    trap '[[ -z "$TMP_DIR" || ! -d "$TMP_DIR" ]] || rm -rf -- "$TMP_DIR"' EXIT
    git clone "${REPO_URL}" "${TMP_DIR}"
}

# Aucune écriture système avant cette vérification : le commit demandé doit
# être un ancêtre de (ou égal à) origin/main du clone frais. Le clone est
# ensuite basculé sur ce commit pour que staging et Java correspondent.
verify_commit_on_main() {
    git -C "${TMP_DIR}" fetch -q origin main \
        || error "Récupération de origin/main impossible ; aucun changement effectué."
    if ! git -C "${TMP_DIR}" merge-base --is-ancestor "${EXISTING_COMMIT}" origin/main; then
        error "Commit ${EXISTING_COMMIT} absent de origin/main (inconnu ou non ancêtre) ; aucun changement effectué."
    fi
    git -C "${TMP_DIR}" checkout -q "${EXISTING_COMMIT}" \
        || error "Bascule du clone sur le commit ${EXISTING_COMMIT} impossible ; aucun changement effectué."
}

# Lecture déclarative du seul .env du compte (env_parse.sh du clone root privé,
# dans un bash enfant : jamais de source du .env, dont PZ_USER peut écrire le
# contenu). Seuls JAVA_VERSION et PZ_JDK_SOURCE sont repris, validés ici.
read_existing_java_config() {
    local env_file="${INSTALL_DIR}/.env" values=""
    values="$(env PZ_USER="${PZ_USER}" bash -c '
        unset JAVA_VERSION PZ_JDK_SOURCE JAVA_PACKAGE JAVA_PATH
        source "$1" || exit 1
        parse_env_declarative "$2" || exit 1
        printf "%s %s\n" "${JAVA_VERSION:-25}" "${PZ_JDK_SOURCE:-debian}"
    ' _ "${TMP_DIR}/data/scripts/lib/env_parse.sh" "${env_file}")" \
        || error "Lecture déclarative du .env refusée : ${env_file} ; aucun changement effectué."
    read -r EXISTING_JAVA_VERSION EXISTING_JDK_SOURCE <<< "${values}"
    [[ "${EXISTING_JAVA_VERSION}" =~ ^[0-9]+$ && "${EXISTING_JDK_SOURCE}" =~ ^(debian|temurin)$ ]] \
        || error "Configuration Java invalide dans ${env_file} (version='${EXISTING_JAVA_VERSION:-?}', source='${EXISTING_JDK_SOURCE:-?}') ; aucun changement effectué."
    log "Java demandé par ${env_file} : version ${EXISTING_JAVA_VERSION}, source ${EXISTING_JDK_SOURCE}."
}

# Java installé en root, paquet résolu par jdk_matrix.sh des scripts stagés.
# Temurin sans candidat APT : arrêt explicite, aucune source déclarée ici.
install_java_existing() {
    # shellcheck disable=SC1090
    source "${LIBEXEC_DIR}/data/scripts/lib/jdk_matrix.sh"
    export JAVA_VERSION="${EXISTING_JAVA_VERSION}" PZ_JDK_SOURCE="${EXISTING_JDK_SOURCE}"
    apt-get update -qq
    resolve_java_package
    if [[ "${PZ_JDK_SOURCE}" == "temurin" ]] && ! apt_package_available "${JAVA_PACKAGE}"; then
        error "Paquet ${JAVA_PACKAGE} sans candidat APT : déclarer la source Adoptium (Temurin) en root, puis relancer l'installateur."
    fi
    log "Installation du paquet Java ${JAVA_PACKAGE}..."
    DEBIAN_FRONTEND=noninteractive apt-get install -yqq "${JAVA_PACKAGE}"
    verify_java_version "${JAVA_VERSION}"
}

# Sudoers réécrit par l'entrée étroite des scripts root stagés : rien d'autre
# de setupSystem.sh (compte, paquets, pare-feu, PATH) n'est exécuté ici.
install_sudoers_existing() {
    [[ -n "$STAGED_ROOT_HELPERS" ]] || error "Helpers root non stagés."
    bash "${LIBEXEC_DIR}/install/setupSystem.sh" --sudoers-only "${PZ_USER}"
}

run_existing_installation() {
    validate_pz_user
    check_existing_destination
    clone_existing_repo
    verify_commit_on_main
    read_existing_java_config
    stage_root_helpers "${TMP_DIR}"
    install_java_existing
    install_sudoers_existing
    echo ""
    log "=========================================="
    log "  Scripts root, Java et sudoers mis à jour (installation existante)."
    log "=========================================="
    log "Aucun service, le monde, le .env ni le code du compte n'ont été touchés ; rien n'a été arrêté ni redémarré."
    log "Relancer cette commande après chaque changement de data/scripts ou data/setupTemplates."
}

# Le code privilégié conserve sa structure relative, indépendamment du home.
# Aucun repli vers un arbre manager-owned n'est autorisé après le chown.
stage_root_helpers() {
    local src_root="$1" path="${LIBEXEC_DIR}"
    while [[ "$path" != / ]]; do
        if [[ -e "$path" || -L "$path" ]]; then
            [[ ! -L "$path" && "$(stat -c %u "$path")" == 0 ]] \
                || error "Chemin libexec non fiable : $path"
            [[ $(( 8#$(stat -c %a "$path") & 0022 )) == 0 ]] \
                || error "Chemin libexec modifiable par un tiers : $path"
        fi
        path="$(dirname "$path")"
    done
    if [[ -e "${LIBEXEC_DIR}/data" || -L "${LIBEXEC_DIR}/data" ]]; then
        [[ -z "$(find "${LIBEXEC_DIR}/data" \( -type l -o ! -uid 0 -o -perm /0022 \) -print -quit)" ]] \
            || error "Arbre libexec préexistant non fiable."
    fi
    install -d -m 0755 "${LIBEXEC_DIR}"
    # Remplacement complet, jamais une fusion : un helper supprimé ou
    # renommé dans ce commit ne doit pas rester exécutable en root depuis
    # l'ancien arbre. Le nouvel arbre est construit et contrôlé dans un
    # staging voisin, puis permuté avec l'ancien (gardé en repli jusqu'au
    # succès du second renommage). Tout échec avant la permutation laisse
    # l'ancien arbre intact.
    local staging="" backup=""
    staging="$(mktemp -d "${LIBEXEC_DIR}/.data-staging-XXXXXXXX")" \
        || error "Staging libexec impossible ; ancien arbre intact."
    if ! cp -a "${src_root}/data/scripts" "${src_root}/data/setupTemplates" "${staging}/" \
        || ! chown -R root:root "${staging}" \
        || ! chmod -R u+rwX,go+rX,go-w "${staging}" \
        || [[ -n "$(find "${staging}" \( -type l -o ! -uid 0 -o -perm /0022 \) -print -quit)" ]]; then
        rm -rf -- "${staging}"
        error "Construction du staging libexec refusée ; ancien arbre intact."
    fi
    if [[ -e "${LIBEXEC_DIR}/data" || -L "${LIBEXEC_DIR}/data" ]]; then
        backup="$(mktemp -du "${LIBEXEC_DIR}/.data-old-XXXXXXXX")" \
            || { rm -rf -- "${staging}"; error "Repli libexec impossible ; ancien arbre intact."; }
        mv -- "${LIBEXEC_DIR}/data" "${backup}" \
            || { rm -rf -- "${staging}"; error "Permutation libexec impossible ; ancien arbre intact."; }
    fi
    # Fenêtre courte entre les deux renommages, NON atomique : data est
    # absent pendant ce laps. Aucun helper ne doit être lancé dans cet
    # intervalle — l'installateur tient tout le processus, sans concurrence.
    if ! mv -- "${staging}" "${LIBEXEC_DIR}/data"; then
        if [[ -n "${backup}" ]]; then
            mv -- "${backup}" "${LIBEXEC_DIR}/data" \
                || error "Échec de la permutation libexec ET restauration de l'ancien arbre impossible : ancien arbre en ${backup} (restaurer par mv ${backup} ${LIBEXEC_DIR}/data)."
        fi
        error "Permutation du staging libexec impossible ; ancien arbre restauré."
    fi
    if [[ -n "${backup}" ]]; then
        rm -rf -- "${backup}" || warn "Nettoyage du repli libexec impossible : ${backup}"
    fi
    if [[ -d "${LIBEXEC_DIR}/install" && ! -L "${LIBEXEC_DIR}/install" ]]; then
        rm -rf -- "${LIBEXEC_DIR}/install"
    fi
    ln -sfn data/scripts/install "${LIBEXEC_DIR}/install"
    STAGED_ROOT_HELPERS=1
}

run_setup() {
    log "Running system setup for user: ${PZ_USER}..."
    # Le .env est encore dans TMP_DIR à ce stade (move_to_home n'a pas eu lieu) :
    # on le passe explicitement, sinon setupSystem.sh cherche dans un home pas
    # encore peuplé, ne trouve rien, et pose les règles UFW sur les ports codés en
    # dur en ignorant silencieusement PZ_PORT_* / PZ_PROMETHEUS_PORT.
    [[ -n "$STAGED_ROOT_HELPERS" ]] || error "Helpers root non stagés."
    bash "${LIBEXEC_DIR}/install/setupSystem.sh" "${PZ_USER}" "${TMP_DIR}/.env"
}

configure_env() {
    validate_pz_user
    log "Configuring .env for user: ${PZ_USER}..."
    local env_file="${TMP_DIR}/.env"
    local env_example="${TMP_DIR}/data/setupTemplates/.env.example"

    if [[ -f "$env_example" ]]; then
        # Créé en 600 AVANT d'écrire : le .env reçoit ensuite webhook, token de bot
        # et clé de compte de service, qu'une redirection sous umask 022 exposerait
        # en lecture à toute la machine.
        install -m 600 /dev/null "$env_file"
        sed "s|pzuser|${PZ_USER}|g" "$env_example" > "$env_file"
    fi
}

move_to_home() {
    check_install_destination
    log "Installing to ${INSTALL_DIR}..."
    # -n préserve aussi une destination apparue après le contrôle ; dans ce cas
    # mv peut réussir sans déplacer le staging, donc ne jamais chown la cible.
    mv -T -n -- "${TMP_DIR}" "${INSTALL_DIR}"
    [[ ! -e "$TMP_DIR" && ! -L "$TMP_DIR" ]] \
        || error "Destination apparue pendant l'installation : ${INSTALL_DIR}. Installation refusée."
    chown -R "${PZ_USER}:${PZ_USER}" "${INSTALL_DIR}"
}

run_initial_config() {
    log "Running initial configuration (this may take a while)..."
    [[ -n "$STAGED_ROOT_HELPERS" ]] || error "Helpers root non stagés."
    bash "${LIBEXEC_DIR}/install/configurationInitiale.sh" --manager-root "${INSTALL_DIR}" zomboid --force
}

print_success() {
    echo ""
    log "=========================================="
    log "  pzmanager installed successfully!"
    log "=========================================="
    echo ""
    echo "Next steps:"
    echo "  1. Switch to ${PZ_USER}:  su - ${PZ_USER}"
    echo "  2. Go to pzmanager:   cd ${INSTALL_DIR}"
    echo "  3. Start server:      pzm server start"
    echo ""
    echo "Documentation: ${INSTALL_DIR}/docs/"
    echo ""
}

main() {
    echo ""
    echo "  ____  _____                                         "
    echo " |  _ \|__  /_ __ ___   __ _ _ __   __ _  __ _  ___ _ __ "
    echo " | |_) | / /| '_ \` _ \ / _\` | '_ \ / _\` |/ _\` |/ _ \ '__|"
    echo " |  __/ / /_| | | | | | (_| | | | | (_| | (_| |  __/ |   "
    echo " |_|   /____|_| |_| |_|\__,_|_| |_|\__,_|\__, |\___|_|   "
    echo "                                         |___/           "
    echo ""
    echo " Project Zomboid Server Manager - Installer (user: ${PZ_USER})"
    echo ""

    parse_install_args "$@"
    check_root
    if [[ -n "${EXISTING_COMMIT}" ]]; then
        check_os
        check_dependencies_existing
        run_existing_installation
        return 0
    fi
    check_install_destination
    check_os
    check_dependencies
    clone_repo
    # configure_env AVANT run_setup (qui lit les ports du .env), et run_setup
    # avant move_to_home (dont le chown a besoin de l'utilisateur créé par
    # create_user).
    configure_env
    # Stage obligatoire depuis le clone root privé, avant tout chown.
    stage_root_helpers "${TMP_DIR}"
    run_setup
    move_to_home
    run_initial_config
    print_success
}

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
    main "$@"
fi
