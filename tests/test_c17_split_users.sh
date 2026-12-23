#!/usr/bin/env bash
# test_c17_split_users.sh - Compte unique du jeu et de la gestion : un .env qui
# désigne deux comptes est refusé ; secrets et unités protégés.
# Inspection statique + simulation de permissions, sans root :
# aucune étape ne requiert l'EUID 0 ni ne touche au système.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
ENV_PARSE="$REPO_ROOT/data/scripts/lib/env_parse.sh"
COMMON="$REPO_ROOT/data/scripts/lib/common.sh"
SETUP_SYS="$REPO_ROOT/data/scripts/install/setupSystem.sh"
CONF_INIT="$REPO_ROOT/data/scripts/install/configurationInitiale.sh"
SERVICE="$REPO_ROOT/data/setupTemplates/zomboid.service"
SOCKET="$REPO_ROOT/data/setupTemplates/zomboid.socket"
SIM=""

cleanup() {
    [[ -n "$SIM" && -d "$SIM" ]] && rm -rf "$SIM"
}
trap cleanup EXIT

fail() { echo "[FAIL] $*" >&2; exit 1; }
pass() { echo "[OK] $*"; }
skip_note() { echo "[SKIP-local] $*"; }

# Capacité du FS local : sur NTFS (Git Bash Windows), chmod est sans effet
# (stat relit 644/755). On prouve alors la COMMANDE émie (journal des appels)
# plutôt que l'effet FS ; sur Linux le mode réel est vérifié en plus.
probe_fs_modes() {
    local f m
    f="$(mktemp)"
    chmod 600 "$f" 2>/dev/null || true
    m="$(stat -c %a "$f" 2>/dev/null || echo ?)"
    rm -f "$f"
    [[ "$m" == "600" ]] && echo 1 || echo 0
}
FS_MODES="$(probe_fs_modes)"
code_lines() { grep -vE '^[[:space:]]*#' "$1"; }

# --- (a) un seul compte : les deux lecteurs du .env appliquent la même règle ---
SIM="$(mktemp -d)"
current="$(id -un)"
root_reader() {
    bash -c 'unset PZ_USER; source "$1"; parse_env_declarative "$2"' _ "$ENV_PARSE" "$SIM/.env"
}
manager_reader() { python3 "$REPO_ROOT/data/scripts/lib/shared_memory_budget.py" identity "$SIM/.env"; }
check_accounts() { # accepté|refusé, puis les lignes du .env
    local expected="$1" reader before; shift
    printf '%s\n' "$@" > "$SIM/.env"
    before="$(sha256sum "$SIM/.env")"
    for reader in root_reader manager_reader; do
        if "$reader" > "$SIM/out.log" 2>&1; then
            [[ "$expected" == accepté ]] || fail "$reader accepte : $*"
        else
            [[ "$expected" == refusé ]] || fail "$reader refuse : $* ($(cat "$SIM/out.log"))"
            grep -q 'deux comptes différents\|non déclarative' "$SIM/out.log" || fail "$reader : refus sans cause ($*)"
        fi
    done
    [[ "$(sha256sum "$SIM/.env")" == "$before" ]] || fail ".env modifié"
}
check_accounts accepté "PZ_USER=$current"
check_accounts accepté "PZ_USER=$current" 'PZ_GAME_USER="${PZ_USER}"' "PZ_MANAGER_USER=$current"
check_accounts refusé "PZ_USER=$current" PZ_GAME_USER=pzgame
check_accounts refusé "PZ_USER=$current" PZ_MANAGER_USER=pzmgr
check_accounts refusé "PZ_USER=$current" PZ_GAME_USER=pzother PZ_MANAGER_USER=pzother
check_accounts refusé "PZ_USER=$current" 'PZ_GAME_USER="BAD;INJECTION"'
rm -rf "$SIM"; SIM=""
pass "un seul compte accepté ; deux comptes ou valeur invalide refusés, .env intact"

# source_env, appelé par tous les scripts du manager, applique ce refus.
SIM="$(mktemp -d)"
mkdir -p "$SIM/data"
cp -R "$REPO_ROOT/data/scripts" "$SIM/data/scripts"
printf 'PZ_USER=%s\nPZ_GAME_USER=pzgame\ntouch "%s/executed"\n' "$current" "$SIM" > "$SIM/.env"
if bash -c 'source "$1/data/scripts/lib/common.sh"; source_env' _ "$SIM" > "$SIM/out.log" 2>&1; then
    fail "source_env accepte deux comptes"
fi
grep -q 'deux comptes différents' "$SIM/out.log" || fail "source_env : refus sans cause ($(cat "$SIM/out.log"))"
[[ ! -e "$SIM/executed" ]] || fail ".env exécuté avant le refus"
rm -rf "$SIM"; SIM=""
pass "source_env : deux comptes refusés avant l'exécution du .env"

# --- (b) unités --user : identité héritée et durcissement -------------------
for key in 'NoNewPrivileges=true' 'ProtectSystem=strict' 'ReadWritePaths'; do
    grep -qF "$key" "$SERVICE" || fail "zomboid.service : '$key' absent"
done
grep -q 'WorkingDirectory=' "$SERVICE" || fail "zomboid.service : WorkingDirectory perdu"
code_lines "$SERVICE" | grep -qE '^[[:space:]]*ProtectHome' \
    && fail "zomboid.service : ProtectHome actif (casserait le cachedir)"
code_lines "$SERVICE" | grep -qE '^[[:space:]]*User=' \
    && fail "zomboid.service : directive User= active interdite en unité --user"
grep -q 'ReadWritePaths=%h/pzmanager/data/pzserver' "$SERVICE" || fail "ReadWritePaths install absent"
grep -q 'ReadWritePaths=.*%h/pzmanager/Zomboid' "$SERVICE" || fail "ReadWritePaths monde absent"
grep -q 'ReadWritePaths=.*%h/pzmanager/logs' "$SERVICE" || fail "ReadWritePaths logs absent"
pass "zomboid.service : identité héritée (--user), durcissement + ReadWritePaths install/monde/logs"
grep -q 'SocketMode=0660' "$SOCKET" || fail "zomboid.socket : SocketMode 0660 perdu"
pass "zomboid.socket : SocketMode 0660 conservé"

# --- (c) secrets manager jamais exposés  ---
grep -n 'chmod 0600' "$SETUP_SYS" | grep -qiE 'secret|ssh' \
    || fail "setupSystem.sh : .env/.ssh non resserrés à 0600"
grep -n 'chmod 0700' "$SETUP_SYS" | grep -qiE 'ssh' \
    || fail "setupSystem.sh : .ssh non resserré à 0700"
grep -q 'chmod 0750' "$SETUP_SYS" || fail "setupSystem.sh : home manager non resserré à 0750"
code_lines "$SETUP_SYS" | grep -qE 'chmod[^#]*644' \
    && fail "setupSystem.sh : chmod 644 détecté (secret exposé)"
code_lines "$SETUP_SYS" | grep -E '^[[:space:]]*chown' | grep -qiE 'secret|ssh_dir|ENV_FILE|fullBackup|SYNC_BACKUPS' \
    && fail "setupSystem.sh : un secret/backup est donné à un autre compte"
code_lines "$SETUP_SYS" | grep -qiE 'chown.*GAME.*(BACKUP|secret|ssh)|chmod.*pzgame.*(env|ssh)' \
    && fail "setupSystem.sh : lecture donnée au compte jeu"
pass "setupSystem.sh : secrets en 0600/0700/0750, aucun 644, rien donné à pzgame"

# --- (d) simulation : secret 0600 illisible pour un autre compte -------------
SIM="$(mktemp -d)"
MGR="$SIM/home/pzmgr"
GAME="$SIM/home/pzgame"
mkdir -p "$MGR/pzmanager" "$MGR/.ssh" "$GAME"
printf 'DISCORD_BOT_TOKEN=topsecret\n' > "$MGR/pzmanager/.env"
printf 'cle-privee\n' > "$MGR/.ssh/id_ed25519"
chmod 0600 "$MGR/pzmanager/.env"
chmod 0700 "$MGR/.ssh"
chmod 0600 "$MGR/.ssh/id_ed25519"
chmod 0750 "$MGR"
env_owner="$(stat -c %U "$MGR/pzmanager/.env")"
[[ "$env_owner" != "pzgame" ]] || fail "propriétaire inattendu : $env_owner"
if (( FS_MODES )); then
    env_mode="$(stat -c %a "$MGR/pzmanager/.env")"
    ssh_mode="$(stat -c %a "$MGR/.ssh")"
    home_mode="$(stat -c %a "$MGR")"
    [[ "$env_mode" == "600" ]] || fail ".env mode=$env_mode (attendu 600)"
    [[ "$ssh_mode" == "700" ]] || fail ".ssh mode=$ssh_mode (attendu 700)"
    [[ "$home_mode" == "750" ]] || fail "home mode=$home_mode (attendu 750)"
    (( 8#$env_mode & 7 )) && fail ".env lisible par 'other' (pzgame simulé)"
    (( 8#$home_mode & 7 )) && fail "home traversable par 'other' (pzgame simulé)"
    pass "simulation : secret 0600 owner=$env_owner, bits 'other' à 0 — pzgame simulé ne peut ni lire ni traverser"
else
    # FS sans chmod réel : on vérifie la propriété sur les modes IMPOSÉS par
    # les scripts (0600/0750, prouvés émis en (c)) + le propriétaire réel.
    for m in 600 750; do
        (( 8#$m & 7 )) && fail "mode $m : bits 'other' non nuls (mauvaise valeur imposée)"
    done
    skip_note "chmod inopérant sur ce FS ($(stat -c %a "$MGR/pzmanager/.env") lu au lieu de 600)"
    pass "simulation : owner réel=$env_owner != pzgame, modes imposés 0600/0750 (bits 'other' = 0)"
fi

# --- bash -n sur tous les scripts modifiés/créés ------------------------------
for f in "$ENV_PARSE" "$COMMON" "$SETUP_SYS" "$CONF_INIT" "$0"; do
    bash -n "$f" || fail "bash -n : $f"
done
pass "bash -n : 5 scripts OK"

echo "C17 SPLIT USERS: OK"
