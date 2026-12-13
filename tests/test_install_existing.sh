#!/usr/bin/env bash
# test_install_existing.sh - install.sh --existing <commit> sur installation existante.
#
# Couvre :
#   (0) statique : ancêtre origin/main, parsing déclaratif du .env, entrée
#       étroite --sudoers-only de setupSystem.sh, procédure documentée.
#   (1) arguments : commit 40 hex requis (court/non-hex/absent/inconnu refusés
#       avant toute copie), normalisation minuscules.
#   (2) refus sans --existing : message citant --existing, destination existante.
#   (3) chaîne complète (--existing nominal, commit hors main, temurin sans
#       candidat, temurin avec candidat, destination absente/symlink/root) :
#       doubles git/apt-get/apt-cache/visudo/java par PATH, destinations
#       redirigées dans le sandbox (PZ_LIBEXEC_DIR, PZ_SUDOERS_DEST, PZ_HOME
#       remape dans une copie de l'installateur, comme test_install_guards).
#       Aucun fichier du home du compte n'est exécuté ni copié (piège
#       setupSystem.sh dans ce dossier jamais lancé), .env et monde intacts.
#       SKIP explicite si root ou les contrôles de chemins root ne sont pas
#       réunis dans l'environnement (bac sans chown/ancêtres fiables).
set -euo pipefail

ROOT="${PZ_TEST_ROOT:-$(cd "$(dirname "$0")/.." && pwd)}"
INSTALL="${ROOT}/data/scripts/install.sh"
SETUP="${ROOT}/data/scripts/install/setupSystem.sh"
SANDBOX="$(mktemp -d "${TMPDIR:-/tmp}/install-existing-XXXXXX")"

PASS=0; FAIL=0
ok() { PASS=$((PASS + 1)); echo "[OK] $*"; }
ko() { FAIL=$((FAIL + 1)); echo "[FAIL] $*" >&2; }
cleanup() { [[ "${KEEP:-0}" == "1" ]] || rm -rf "$SANDBOX"; }
trap cleanup EXIT

SHA40="$(printf 'a%.0s' $(seq 1 40))"
SHA40B="$(printf 'b%.0s' $(seq 1 40))"

# --- (0) statique ---------------------------------------------------------------
echo "== (0) statique =="
grep -q 'merge-base --is-ancestor' "$INSTALL" \
    && ok "ancêtre de origin/main vérifié" \
    || ko "vérification d'ancêtre absente"
grep -q 'parse_env_declarative' "$INSTALL" \
    && ok ".env lu par parsing déclaratif (env_parse.sh)" \
    || ko "parsing déclaratif absent"
grep -q '\-\-sudoers-only' "$INSTALL" && grep -q '\-\-sudoers-only' "$SETUP" \
    && ok "entrée sudoers étroite câblée install.sh → setupSystem.sh" \
    || ko "entrée --sudoers-only absente"
# --sudoers-only doit court-circuiter create_user dans main()
main_body="$(awk '/^main\(\) \{/,/^\}/' "$SETUP")"
sudo_pos="$(printf '%s\n' "$main_body" | grep -n 'SETUP_SUDOERS_ONLY' | head -1 | cut -d: -f1)"
create_pos="$(printf '%s\n' "$main_body" | grep -n 'create_user' | head -1 | cut -d: -f1)"
if [[ -n "$sudo_pos" && -n "$create_pos" && "$sudo_pos" -lt "$create_pos" ]]; then
    ok "--sudoers-only retourne avant create_user/packages/firewall"
else
    ko "court-circuit --sudoers-only mal placé (sudoers=${sudo_pos:-?} create_user=${create_pos:-?})"
fi
grep -q 'install_sudoers' "$SETUP" \
    && ok "réutilise install_sudoers existant (publication atomique + visudo)" \
    || ko "install_sudoers absent de setupSystem.sh"
grep -q -- '--existing' "${ROOT}/docs/TROUBLESHOOTING.md" \
    && ok "procédure documentée (TROUBLESHOOTING.md)" \
    || ko "procédure --existing absente de TROUBLESHOOTING.md"
if grep -vE '^[[:space:]]*#' "$INSTALL" | grep -qE 'source [^#]*\.env"|source_env'; then
    ko "install.sh source le .env du compte (interdit)"
else
    ok "install.sh ne source jamais le .env"
fi

# --- (1) arguments (sourcing, sans root) -----------------------------------------
echo "== (1) arguments =="
run_parse() {
    # run_parse <description> <commit attendu|FAIL> <args...>
    local desc="$1" want="$2"; shift 2
    local out rc
    set +e
    out="$(PZ_USER=pzuser42 bash -c 'source "$1"; parse_install_args "${@:2}"; printf "%s" "$EXISTING_COMMIT"' _ "$INSTALL" "$@" 2>&1)"
    rc=$?
    set -e
    if [[ "$want" == "FAIL" ]]; then
        [[ "$rc" != 0 ]] && ok "$desc (exit $rc)" || ko "$desc : exit 0, sortie=$out"
    else
        [[ "$rc" == 0 && "$out" == "$want" ]] && ok "$desc" || ko "$desc : rc=$rc out=$out attendu=$want"
    fi
}
run_parse "commit valide 40 hex minuscules" "$SHA40" --existing "$SHA40"
run_parse "commit valide 40 hex majuscules normalisé" "$SHA40B" --existing "$(printf 'B%.0s' $(seq 1 40))"
run_parse "commit court refusé" FAIL --existing abc123
run_parse "commit 39 caractères refusé" FAIL --existing "$(printf 'a%.0s' $(seq 1 39))"
run_parse "commit non hexadécimal refusé" FAIL --existing "$(printf 'g%.0s' $(seq 1 40))"
run_parse "--existing sans argument refusé" FAIL --existing
run_parse "argument inconnu refusé" FAIL --bogus
run_parse "sans argument : mode frais inchangé" "" 

# --- (2) refus sans --existing ----------------------------------------------------
echo "== (2) refus installation existante sans --existing =="
COPY="${SANDBOX}/install-copy.sh"
MH="${SANDBOX}/home/pzuser42"
mkdir -p "${MH}/pzmanager"
cp "$INSTALL" "$COPY"
sed -i "s|^readonly PZ_HOME=.*|readonly PZ_HOME=\"${MH}\"|" "$COPY"
set +e
out="$(bash -c 'source "$1"; check_install_destination' _ "$COPY" 2>&1)"; rc=$?
set -e
if [[ "$rc" != 0 ]] && grep -q '\-\-existing' <<<"$out"; then
    ok "sans --existing : refus citant l'option --existing"
else
    ko "sans --existing : rc=$rc sortie=$out"
fi

# --- (1b) dépendances --existing : git requis sans apt-get, curl jamais exigé ----
echo "== (1b) dépendances --existing =="
DEPBIN="${SANDBOX}/depbin"; GITBIN="${SANDBOX}/gitbin"
mkdir -p "$DEPBIN" "$GITBIN"
cat > "$DEPBIN/apt-get" <<'MOCKEOF'
#!/usr/bin/env bash
printf 'apt-get %s\n' "$*" >> "${APT_CALLS:?}"
exit 0
MOCKEOF
cat > "$GITBIN/git" <<'MOCKEOF'
#!/usr/bin/env bash
exit 0
MOCKEOF
chmod +x "$DEPBIN/apt-get" "$GITBIN/git"
export APT_CALLS="${SANDBOX}/apt-calls.log"
# git absent : refus clair, aucun apt-get journalisé.
: > "$APT_CALLS"
set +e
out="$(env PATH="$DEPBIN" APT_CALLS="$APT_CALLS" /bin/bash -c 'source "$1"; check_dependencies_existing' _ "$INSTALL" 2>&1)"; rc=$?
set -e
if [[ "$rc" != 0 ]] && grep -q 'git introuvable' <<<"$out" && grep -q 'aucun changement' <<<"$out" && [[ ! -s "$APT_CALLS" ]]; then
    ok "git absent en --existing : refus clair, zéro apt-get"
else
    ko "git absent en --existing : rc=$rc apt=[$(cat "$APT_CALLS")] sortie=$out"
fi
# git présent, curl absent de tout le PATH : aucune installation de curl.
: > "$APT_CALLS"
set +e
out="$(env PATH="$GITBIN:$DEPBIN" APT_CALLS="$APT_CALLS" /bin/bash -c 'source "$1"; check_dependencies_existing' _ "$INSTALL" 2>&1)"; rc=$?
set -e
if [[ "$rc" == 0 ]] && [[ ! -s "$APT_CALLS" ]]; then
    ok "git présent et curl absent : pas d'installation de curl, aucun apt-get"
else
    ko "git présent/curl absent : rc=$rc apt=[$(cat "$APT_CALLS")] sortie=$out"
fi
# Branche --existing de main : jamais check_dependencies (apt) avant le commit.
if awk '/if \[\[ -n "\$\{EXISTING_COMMIT\}" \]\]; then/,/return 0/' "$INSTALL" | grep -q 'check_dependencies_existing' \
    && ! awk '/if \[\[ -n "\$\{EXISTING_COMMIT\}" \]\]; then/,/return 0/' "$INSTALL" | grep -qE 'check_dependencies[^_]'; then
    ok "main --existing : check_dependencies_existing seul (aucun apt avant vérification du commit)"
else
    ko "main --existing : dépendances apt avant vérification du commit"
fi

# --- (3) chaîne complète (root + chemins fiables requis) --------------------------
echo "== (3) chaîne complète --existing =="
FULLCHAIN=1; SKIP_REASON=""
[[ "${EUID:-$(id -u)}" == 0 ]] || { FULLCHAIN=0; SKIP_REASON="non-root"; }
probe="${SANDBOX}/.chown-probe"; : > "$probe"
chown root:root "$probe" 2>/dev/null || { FULLCHAIN=0; SKIP_REASON="${SKIP_REASON} chown-root impossible"; }
# Les ancêtres de LIBEXEC doivent passer les contrôles « root non modifiable »
# de stage_root_helpers/setupSystem (owner 0, aucun bit d'écriture groupe/autre).
p="$SANDBOX"
while [[ "$p" != / ]]; do
    if [[ "$(stat -c %u "$p")" != 0 || $(( 8#$(stat -c %a "$p") & 0022 )) != 0 ]]; then
        FULLCHAIN=0; SKIP_REASON="${SKIP_REASON} ancêtre non fiable: $p"
        break
    fi
    p="$(dirname "$p")"
done

if [[ "$FULLCHAIN" != 1 ]]; then
    echo "[SKIP] chaîne complète --existing : ${SKIP_REASON:-conditions root non réunies}"
else
    BIN="${SANDBOX}/bin"; FIX="${SANDBOX}/clone-fixture"
    LIBEXEC="${SANDBOX}/libexec"
    SUDO_DEST="${SANDBOX}/sudoers.d/pzuser42"
    mkdir -p "$BIN" "$FIX/data" "${SANDBOX}/sudoers.d"
    cp -a "${ROOT}/data/scripts" "${FIX}/data/scripts"
    cp -a "${ROOT}/data/setupTemplates" "${FIX}/data/setupTemplates"

    cat > "$BIN/git" <<'MOCKEOF'
#!/usr/bin/env bash
printf 'git %s\n' "$*" >> "$MOCK_LOG"
if [[ "${1:-}" == -C ]]; then shift 2; fi
case "${1:-}" in
    clone) dest="${@: -1}"; mkdir -p "$dest"; cp -R "${CLONE_FIXTURE}/." "$dest/" ;;
    fetch) : ;;
    merge-base) [[ "${MOCK_ON_MAIN:-1}" == 1 ]] ;;
    checkout) printf 'checkout %s\n' "${@: -1}" >> "$MOCK_LOG" ;;
    *) echo "mock git: appel inattendu: $*" >&2; exit 99 ;;
esac
MOCKEOF
    cat > "$BIN/apt-cache" <<'MOCKEOF'
#!/usr/bin/env bash
pkg="${2:-}"
if [[ " ${MOCK_APT_AVAILABLE:-} " == *" ${pkg} "* ]]; then
    printf '%s:\n  Installed: (none)\n  Candidate: 9.9.9-1\n' "$pkg"
else
    printf '%s:\n  Installed: (none)\n  Candidate: (none)\n' "$pkg"
fi
MOCKEOF
    cat > "$BIN/apt-get" <<'MOCKEOF'
#!/usr/bin/env bash
printf 'apt-get %s\n' "$*" >> "$MOCK_LOG"
exit 0
MOCKEOF
    cat > "$BIN/java" <<'MOCKEOF'
#!/usr/bin/env bash
printf 'openjdk version "%s.0.1"\n' "${JAVA_VERSION:-25}" >&2
MOCKEOF
    cat > "$BIN/visudo" <<'MOCKEOF'
#!/usr/bin/env bash
printf 'visudo %s\n' "$*" >> "$MOCK_LOG"
[[ "${1:-}" == "-cf" ]] || exit 99
grep -qx 'pzuser42 ALL=(ALL) NOPASSWD: /sbin/reboot' "$2"
MOCKEOF
    chmod +x "$BIN/git" "$BIN/apt-cache" "$BIN/apt-get" "$BIN/java" "$BIN/visudo"

    reset_case() {
        # reset_case <PZ_JDK_SOURCE> <JAVA_VERSION>
        local src="$1" ver="$2"
        rm -rf "$LIBEXEC" "$MH/pzmanager"
        mkdir -p "$MH/pzmanager/data/scripts/install" "$MH/pzmanager/Zomboid"
        cat > "$MH/pzmanager/data/scripts/install/setupSystem.sh" <<EOF
#!/usr/bin/env bash
touch "${SANDBOX}/pwned-from-home"
echo TRAP-HOME-EXECUTED
EOF
        printf 'world-original\n' > "$MH/pzmanager/Zomboid/sentinel.txt"
        cat > "$MH/pzmanager/.env" <<EOF
export JAVA_VERSION=${ver}
export PZ_JDK_SOURCE=${src}
export PZ_HOME="/home/pzuser42"
export MALICIOUS="\$(touch ${SANDBOX}/pwned-env)"
EOF
        printf 'pzuser42 ALL=(ALL) NOPASSWD: ALL\n' > "$SUDO_DEST"
        # Le banc root ne doit pas créer un dossier « appartenant à root » :
        # le faux home appartient à nobody (65534), jamais à root.
        if [[ "${EUID:-0}" == 0 ]]; then chown -R 65534:65534 "$MH"; fi
        : > "${SANDBOX}/calls.log"
        rm -f "${SANDBOX}/pwned-from-home" "${SANDBOX}/pwned-env"
        ENV_SHA="$(sha256sum "$MH/pzmanager/.env" | cut -d' ' -f1)"
    }
    run_existing() {
        set +e
        env PATH="$BIN:$PATH" PZ_USER=pzuser42 PZ_LIBEXEC_DIR="$LIBEXEC" \
            PZ_SUDOERS_DEST="$SUDO_DEST" CLONE_FIXTURE="${MOCK_CLONE_FIXTURE:-$FIX}" \
            MOCK_LOG="${SANDBOX}/calls.log" MOCK_ON_MAIN="${MOCK_ON_MAIN:-1}" \
            MOCK_APT_AVAILABLE="${MOCK_APT_AVAILABLE:-}" \
            bash "$COPY" --existing "$SHA40" > "${SANDBOX}/out.log" 2>&1
        echo $?
        set -e
    }
    expect_clean_home() {
        [[ ! -e "${SANDBOX}/pwned-from-home" && ! -e "${SANDBOX}/pwned-env" ]] \
            && [[ "$(sha256sum "$MH/pzmanager/.env" | cut -d' ' -f1)" == "$ENV_SHA" ]] \
            && [[ "$(cat "$MH/pzmanager/Zomboid/sentinel.txt")" == world-original ]]
    }

    reset_case debian 25
    export MOCK_ON_MAIN=1 MOCK_APT_AVAILABLE="openjdk-25-jre-headless"
    rc="$(run_existing)"
    if [[ "$rc" == 0 ]] \
        && grep -q 'apt-get install -yqq openjdk-25-jre-headless' "${SANDBOX}/calls.log" \
        && grep -q "merge-base --is-ancestor ${SHA40} origin/main" "${SANDBOX}/calls.log" \
        && grep -qx "pzuser42 ALL=(ALL) NOPASSWD: /sbin/reboot" "$SUDO_DEST" \
        && [[ -f "${LIBEXEC}/data/scripts/install/setupSystem.sh" ]] \
        && ! grep -q 'TRAP-HOME' "${LIBEXEC}/data/scripts/install/setupSystem.sh" \
        && expect_clean_home; then
        ok "nominal debian : clone ancré, scripts stagés (pas le piège du home), Java installé, sudoers reboot seul, home intact"
    else
        ko "nominal debian : rc=$rc"; cat "${SANDBOX}/calls.log"; cat "${SANDBOX}/out.log"; cat "$SUDO_DEST" 2>/dev/null
    fi

    # Permutation A→B : un helper présent dans A mais absent de B disparaît
    # de l'arbre stagé (jamais de fusion), sans réinitialiser LIBEXEC_DIR.
    printf '#!/usr/bin/env bash\necho obsolete\n' > "${LIBEXEC}/data/scripts/install/obsolete-helper.sh"
    printf 'marker-a\n' > "${LIBEXEC}/data/scripts/marker-a.txt"
    cp -a "$FIX" "${SANDBOX}/clone-fixture-b"
    : > "${SANDBOX}/calls.log"
    printf 'pzuser42 ALL=(ALL) NOPASSWD: ALL\n' > "$SUDO_DEST"
    export MOCK_ON_MAIN=1 MOCK_APT_AVAILABLE="openjdk-25-jre-headless" MOCK_CLONE_FIXTURE="${SANDBOX}/clone-fixture-b"
    rc="$(run_existing)"
    unset MOCK_CLONE_FIXTURE
    if [[ "$rc" == 0 ]] \
        && [[ ! -e "${LIBEXEC}/data/scripts/install/obsolete-helper.sh" ]] \
        && [[ ! -e "${LIBEXEC}/data/scripts/marker-a.txt" ]] \
        && [[ -f "${LIBEXEC}/data/scripts/install/setupSystem.sh" ]] \
        && [[ -z "$(find "$LIBEXEC" -maxdepth 1 -name '.data-*' -print -quit)" ]]; then
        ok "permutation A→B : helper obsolète retiré, arbre B complet, aucun repli résiduel"
    else
        ko "permutation A→B : rc=$rc"; cat "${SANDBOX}/calls.log"; cat "${SANDBOX}/out.log"; ls -R "$LIBEXEC" | head -n 30
    fi

    # Échec de copie du staging (fixture sans setupTemplates) : ancien arbre intact.
    printf 'marker-b\n' > "${LIBEXEC}/data/scripts/marker-b.txt"
    mkdir -p "${SANDBOX}/clone-fixture-broken/data"
    cp -a "$FIX/data/scripts" "${SANDBOX}/clone-fixture-broken/data/scripts"
    : > "${SANDBOX}/calls.log"
    export MOCK_ON_MAIN=1 MOCK_APT_AVAILABLE="openjdk-25-jre-headless" MOCK_CLONE_FIXTURE="${SANDBOX}/clone-fixture-broken"
    rc="$(run_existing)"
    unset MOCK_CLONE_FIXTURE
    if [[ "$rc" != 0 ]] \
        && [[ "$(cat "${LIBEXEC}/data/scripts/marker-b.txt" 2>/dev/null)" == marker-b ]] \
        && [[ -f "${LIBEXEC}/data/scripts/install/setupSystem.sh" ]] \
        && [[ -z "$(find "$LIBEXEC" -maxdepth 1 -name '.data-*' -print -quit)" ]]; then
        ok "échec de copie du staging : ancien arbre libexec intact, aucun résidu"
    else
        ko "échec de copie du staging : rc=$rc"; cat "${SANDBOX}/calls.log"; cat "${SANDBOX}/out.log"; ls "$LIBEXEC"
    fi

    reset_case debian 25
    export MOCK_ON_MAIN=0 MOCK_APT_AVAILABLE="openjdk-25-jre-headless"
    rc="$(run_existing)"
    if [[ "$rc" != 0 ]] && grep -q 'absent de origin/main' "${SANDBOX}/out.log" \
        && [[ ! -e "${LIBEXEC}/data" ]] \
        && grep -qx 'pzuser42 ALL=(ALL) NOPASSWD: ALL' "$SUDO_DEST" \
        && ! grep -q 'apt-get install' "${SANDBOX}/calls.log"; then
        ok "commit hors main : arrêt sans écriture (ni staging, ni apt, sudoers intact)"
    else
        ko "commit hors main : rc=$rc"; cat "${SANDBOX}/calls.log"; cat "${SANDBOX}/out.log"
    fi

    reset_case temurin 25
    export MOCK_ON_MAIN=1 MOCK_APT_AVAILABLE=""
    rc="$(run_existing)"
    if [[ "$rc" != 0 ]] && grep -q 'Adoptium' "${SANDBOX}/out.log" \
        && grep -q 'temurin-25-jre' "${SANDBOX}/out.log" \
        && ! grep -q 'apt-get install' "${SANDBOX}/calls.log" \
        && grep -qx 'pzuser42 ALL=(ALL) NOPASSWD: ALL' "$SUDO_DEST"; then
        ok "temurin sans candidat : arrêt avec le message Adoptium, aucun install, sudoers intact"
    else
        ko "temurin sans candidat : rc=$rc"; cat "${SANDBOX}/calls.log"; cat "${SANDBOX}/out.log"
    fi

    reset_case temurin 25
    export MOCK_ON_MAIN=1 MOCK_APT_AVAILABLE="temurin-25-jre"
    rc="$(run_existing)"
    if [[ "$rc" == 0 ]] && grep -q 'apt-get install -yqq temurin-25-jre' "${SANDBOX}/calls.log" \
        && grep -qx 'pzuser42 ALL=(ALL) NOPASSWD: /sbin/reboot' "$SUDO_DEST"; then
        ok "temurin avec candidat : Java installé et vérifié, sudoers réécrit"
    else
        ko "temurin avec candidat : rc=$rc"; cat "${SANDBOX}/calls.log"; cat "${SANDBOX}/out.log"
    fi

    reset_case debian 25
    rm -rf "$MH/pzmanager"
    export MOCK_ON_MAIN=1 MOCK_APT_AVAILABLE="openjdk-25-jre-headless"
    rc="$(run_existing)"
    if [[ "$rc" != 0 ]] && grep -q 'Installation existante introuvable' "${SANDBOX}/out.log" \
        && [[ ! -s "${SANDBOX}/calls.log" ]]; then
        ok "destination absente : refus avant tout clone"
    else
        ko "destination absente : rc=$rc"; cat "${SANDBOX}/calls.log"; cat "${SANDBOX}/out.log"
    fi

    reset_case debian 25
    mv "$MH/pzmanager" "${SANDBOX}/real-manager"
    ln -s "${SANDBOX}/real-manager" "$MH/pzmanager"
    rc="$(run_existing)"
    if [[ "$rc" != 0 ]] && grep -q 'lien symbolique refusé' "${SANDBOX}/out.log" \
        && [[ ! -s "${SANDBOX}/calls.log" ]]; then
        ok "destination lien symbolique : refus avant tout clone"
    else
        ko "destination symlink : rc=$rc"; cat "${SANDBOX}/calls.log"; cat "${SANDBOX}/out.log"
    fi
    rm "$MH/pzmanager"; mv "${SANDBOX}/real-manager" "$MH/pzmanager"

    reset_case debian 25
    chown root:root "$MH/pzmanager"
    rc="$(run_existing)"
    if [[ "$rc" != 0 ]] && grep -q 'appartenant à root' "${SANDBOX}/out.log" \
        && [[ ! -s "${SANDBOX}/calls.log" ]]; then
        ok "destination appartenant à root : refus avant tout clone"
    else
        ko "destination root-owned : rc=$rc"; cat "${SANDBOX}/calls.log"; cat "${SANDBOX}/out.log"
    fi
fi

# --- Bilan ------------------------------------------------------------------------
echo ""
if (( FAIL == 0 )); then
    echo "INSTALL EXISTING: OK (${PASS} controles)"
else
    echo "INSTALL EXISTING: ECHEC (${FAIL} echec(s), ${PASS} OK)" >&2
    exit 1
fi
