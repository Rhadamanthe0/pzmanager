#!/usr/bin/env bash
# test_backup_world_loss.sh - Sauvegarde sans monde, rétention et alertes.
#
# Vrais dataBackup.sh, fullBackup.sh, sendDiscord.sh, rsync et zip. Doubles :
# systemd, taskset, timeout (écriture FIFO) et curl. Le double de curl est le
# témoin d'alerte : il note le message reçu et n'ouvre aucune connexion.
# À lancer par tests/run-isolated.py, dans une copie Linux jetable.
set -euo pipefail

ROOT="${PZ_TEST_ROOT:-$(cd "$(dirname "$0")/.." && pwd)}"
BACKUP="${ROOT}/data/scripts/backup/dataBackup.sh"
FULL="${ROOT}/data/scripts/backup/fullBackup.sh"
SANDBOX="$(mktemp -d "${ROOT}/tests/.tmp-world-loss-XXXXXX")"
BIN="${SANDBOX}/bin"
REPO_ENV="${ROOT}/.env"
PASS=0
FAIL=0
ok() { PASS=$(( PASS + 1 )); echo "[OK] $*"; }
ko() { FAIL=$(( FAIL + 1 )); echo "[FAIL] $*" >&2; sed 's/^/  [out] /' "${SANDBOX}/out.log" >&2 || true; }
check() { local label="$1"; shift; if "$@"; then ok "$label"; else ko "$label"; fi; }

cleanup() {
    if [[ -f "${SANDBOX}/env.orig" ]]; then cp -p "${SANDBOX}/env.orig" "$REPO_ENV"; else rm -f "$REPO_ENV"; fi
    rm -rf "$SANDBOX"
}
mkdir -p "$BIN" "${SANDBOX}/rt"
chmod 0700 "${SANDBOX}/rt"
[[ ! -f "$REPO_ENV" ]] || cp -p "$REPO_ENV" "${SANDBOX}/env.orig"
trap cleanup EXIT
printf 'export DISCORD_WEBHOOK="https://temoin.invalid/alerte"\n' > "$REPO_ENV"
export XDG_RUNTIME_DIR="${SANDBOX}/rt"
export ALERTS="${SANDBOX}/alertes.log"

cat > "${BIN}/curl" <<'MOCK'
#!/usr/bin/env bash
cat >> "$ALERTS"
printf '204'
MOCK
cat > "${BIN}/systemctl" <<'MOCK'
#!/usr/bin/env bash
[[ " $* " == *" show "* ]] || exit 0
state="${MOCK_STATE:-inactive}" sub="${MOCK_SUB:-dead}" pid="${MOCK_PID:-0}"
if [[ -n "${MOCK_STOP_FILE:-}" && -e "$MOCK_STOP_FILE" ]]; then state=inactive sub=dead pid=0; fi
printf 'LoadState=loaded\nActiveState=%s\nSubState=%s\nMainPID=%s\nControlPID=0\nInvocationID=fixture\n' \
    "$state" "$sub" "$pid"
MOCK
cat > "${BIN}/systemd-run" <<'MOCK'
#!/usr/bin/env bash
if [[ "${1:-}" == --help ]]; then printf '%s\n' --scope --expand-environment=BOOL; exit 0; fi
while [[ "${1:-}" == --* ]]; do shift; done
exec "$@"
MOCK
printf '#!/usr/bin/env bash\nexit 0\n' > "${BIN}/taskset"
# Le double de timeout n'ouvre jamais le FIFO : il rend le code demandé.
cat > "${BIN}/timeout" <<'MOCK'
#!/usr/bin/env bash
[[ -z "${MOCK_STOP_FILE:-}" ]] || touch "$MOCK_STOP_FILE"
exit "${MOCK_FIFO_RC:-0}"
MOCK
# Le script attend 60 s après un save envoyé : inutile face à un double.
printf '#!/usr/bin/env bash\nexit 0\n' > "${BIN}/sleep"
chmod +x "${BIN}"/*
export PATH="${BIN}:$PATH"

SRC="" BKP="" SYNC=""
fresh_case() {
    local base="${SANDBOX}/$1"
    SRC="${base}/Zomboid" BKP="${base}/dataBackups" SYNC="${base}/fullBackups"
    mkdir -p "$SRC/Server" "$BKP" "$SYNC" "${base}/mgr" "${base}/scripts"
    chmod 0700 "$SRC" "$BKP" "$SYNC"
    echo ini > "$SRC/Server/servertest.ini"
    echo 'export X=1' > "${base}/mgr/.env"
    echo script > "${base}/scripts/x.sh"
    export PZ_SOURCE_DIR="$SRC" BACKUP_DIR="$BKP" BACKUP_LATEST_LINK="$BKP/latest" SYNC_BACKUPS_DIR="$SYNC"
    export PZ_HOME="$base" PZ_MANAGER_DIR="${base}/mgr" PZ_DATA_DIR="${base}/data" PZ_SCRIPTS_DIR="${base}/scripts"
    export WHITELIST_LEDGER="${base}/ledger.csv" PZ_CONTROL_PIPE="${base}/fifo"
    export PZ_SERVER_NAME=servertest BACKUP_WARN_DELAY=0 OFFSITE_BACKUP_COUNT=2
    unset PZ_DB_PATH PZ_INI_PATH MOCK_STATE MOCK_SUB MOCK_PID MOCK_STOP_FILE MOCK_FIFO_RC BACKUP_PRUNE_DRY_RUN
    : > "$ALERTS"
}
add_world() { # RACINE [NOM]
    local name="${2:-servertest}"
    mkdir -p "$1/Saves/Multiplayer/$name" "$1/db"
    echo monde > "$1/Saves/Multiplayer/$name/map_0_0.bin"
    python3 - "$1/db/$name.db" <<'PY'
import sqlite3, sys
with sqlite3.connect(sys.argv[1]) as db: db.execute('CREATE TABLE IF NOT EXISTS whitelist(id INTEGER)')
PY
}
days_ago() { date -d "$1 days ago" +'backup_%Y-%m-%d_%Hh%Mm%Ss'; }
old_snapshot() { # ÂGE_EN_JOURS -> chemin
    local path; path="$BKP/$(days_ago "$1")"
    mkdir -p "$path/Server"; echo ini > "$path/Server/servertest.ini"
    printf '%s\n' "$path"
}
run() { RC=0; bash "$@" > "${SANDBOX}/out.log" 2>&1 || RC=$?; }
snapshots() { find "$BKP" -maxdepth 1 -type d -name 'backup_*' | wc -l; }
zips() { find "$SYNC" -maxdepth 1 -name '*.zip' | wc -l; }
alerted() { grep -q "$1" "$ALERTS"; }
silent() { [[ ! -s "$ALERTS" ]]; }
failed() { (( RC != 0 )); }
passed() { (( RC == 0 )); }

echo '== Monde perdu : échec, alerte, dernière copie gardée =='
for loss in monde base vide racine; do
    fresh_case "perte-$loss"
    older="$(old_snapshot 16)"; add_world "$older"
    kept="$(old_snapshot 15)"; add_world "$kept"
    ln -sfnT "$kept" "$BKP/latest"
    add_world "$SRC"
    case "$loss" in
        monde) rm -rf "$SRC/Saves" ;;
        base) rm -rf "$SRC/db" ;;
        vide) rm -rf "${SRC:?}"/* ;;
        racine) rm -rf "$SRC" ;;
    esac
    run "$BACKUP"
    check "$loss : la sauvegarde échoue" failed
    check "$loss : rien n'est publié" test "$(snapshots)" -eq 2
    check "$loss : le message nomme la copie la plus récente" grep -q "BACKUP_WORLD_MISSING .*${kept##*/}\." "${SANDBOX}/out.log"
    check "$loss : latest inchangé" test "$(readlink "$BKP/latest")" = "$kept"
    check "$loss : dernière copie du monde gardée" test -f "$kept/Saves/Multiplayer/servertest/map_0_0.bin"
    check "$loss : une seule alerte reçue par le témoin" test "$(grep -c '^data = ' "$ALERTS")" -eq 1
    check "$loss : l'alerte nomme la cause" alerted 'monde ou sa base'
done

echo '== Dernière sauvegarde déjà sans monde (publiée par une ancienne version) =='
fresh_case ancienne-version
kept="$(old_snapshot 13)"; add_world "$kept"
bad="$(old_snapshot 1)"; ln -sfnT "$bad" "$BKP/latest"
run "$BACKUP"
check "ancienne version : la sauvegarde échoue" failed
check "ancienne version : copie du monde gardée" test -d "$kept/Saves"
: > "$ALERTS"
run "$FULL"
check "ancienne version : la copie hors-site échoue" failed
check "ancienne version : aucun ZIP publié" test "$(zips)" -eq 0

echo '== Rétention : dernier monde gardé même après changement de nom =='
fresh_case retention
older="$(old_snapshot 40)"; add_world "$older"
kept="$(old_snapshot 30)"; add_world "$kept"
expired="$(old_snapshot 20)"
export PZ_SERVER_NAME=autre
run "$BACKUP"
check "rétention : sauvegarde publiée" passed
check "rétention : dernier monde de 30 jours gardé" test -d "$kept/Saves"
check "rétention : monde plus ancien supprimé" test ! -e "$older"
check "rétention : copie sans monde expirée supprimée" test ! -e "$expired"

echo '== Rétention : la base et le monde peuvent être dans deux copies =='
fresh_case retention-separee
base_only="$(old_snapshot 30)"; add_world "$base_only"
world_only="$(old_snapshot 20)"; add_world "$world_only"; rm -rf "$world_only/db"
export PZ_SERVER_NAME=autre
run "$BACKUP"
check "copies séparées : sauvegarde publiée" passed
check "copies séparées : dernier monde gardé" test -d "$world_only/Saves"
check "copies séparées : dernière base gardée" test -d "$base_only/db"

echo '== Monde présent : rétention normale, aucune alerte =='
fresh_case normal
add_world "$SRC"; expired="$(old_snapshot 20)"; add_world "$expired"
run "$BACKUP"
check "normal : sauvegarde publiée" passed
check "normal : monde dans latest" test -f "$BKP/latest/Saves/Multiplayer/servertest/map_0_0.bin"
check "normal : ancienne copie supprimée" test ! -e "$expired"
check "normal : aucune alerte" silent

echo '== Serveur neuf : sauvegarde possible avant le premier monde =='
fresh_case neuf
run "$BACKUP"
check "neuf : sauvegarde publiée" passed
check "neuf : aucune alerte" silent
/bin/sleep 1.1
run "$BACKUP"
check "neuf : deuxième sauvegarde publiée" passed
for old in 2026-01-01_00-00-00-1 2026-01-02_00-00-00-1 2026-01-03_00-00-00-1; do echo zip > "$SYNC/$old.zip"; done
run "$FULL"
check "neuf : copie hors-site publiée" passed
check "neuf : un ZIP sans monde n'efface aucun ancien ZIP" test "$(zips)" -eq 4
add_world "$SRC"; /bin/sleep 1.1
run "$BACKUP"
check "neuf : premier monde sauvegardé" passed
run "$FULL"
check "neuf : ZIP avec monde publié" passed
check "neuf : la rotation reprend" test "$(zips)" -eq 2

echo '== save non envoyé =='
for save in refus fifo-absent arret; do
    fresh_case "save-$save"
    add_world "$SRC"
    export MOCK_STATE=active MOCK_SUB=running MOCK_PID=123
    [[ "$save" == fifo-absent ]] || mkfifo "$PZ_CONTROL_PIPE"
    case "$save" in
        refus) export MOCK_FIFO_RC=124 ;;
        arret) export BACKUP_WARN_DELAY=1 MOCK_STOP_FILE="${SANDBOX}/arret" ;;
    esac
    run "$BACKUP"
    check "save $save : copie publiée quand même" passed
    check "save $save : alerte reçue par le témoin" alerted 'save'
done
fresh_case save-envoye
add_world "$SRC"; mkfifo "$PZ_CONTROL_PIPE"
export MOCK_STATE=active MOCK_SUB=running MOCK_PID=123
run "$BACKUP"
check "save envoyé : copie publiée" passed
check "save envoyé : aucune alerte" silent
fresh_case save-inutile
add_world "$SRC"
run "$BACKUP"
check "serveur arrêté : aucune alerte" silent

echo
if (( FAIL )); then echo "BACKUP WORLD LOSS: ÉCHEC (${FAIL} échec(s), ${PASS} OK)" >&2; exit 1; fi
echo "BACKUP WORLD LOSS: OK (${PASS} contrôles)"
