# What Is Installed and Configured

Comprehensive documentation of all changes made by pzmanager to the system.

## Project Philosophy

**pzmanager** is designed to be **out-of-the-box**: one-command installation with optimal and secure default configuration.

**Objectives**:
- ✅ **Zero manual configuration**: Everything works immediately after installation
- ✅ **Security by default**: Firewall, dedicated user, minimal permissions
- ✅ **Automations**: Backups, maintenance, automatic updates
- ✅ **Simplicity**: Unified CLI interface, intuitive commands
- ✅ **For beginners**: No system expertise required

This document details **everything** modified on your system to ensure transparency and trust.

## Table of Contents

- [System Packages](#system-packages)
- [User and Permissions](#user-and-permissions)
- [Network Configuration](#network-configuration)
- [Project Zomboid](#project-zomboid)
- [Systemd Services](#systemd-services)
- [Automations](#automations)
- [File Structure](#file-structure)

---

## System Packages

Only packages that are missing get installed — both scripts skip what is already
present.

### Installed by setupSystem.sh

- `sudo`, `curl`: base tooling
- `rsync`: incremental backups with hard links
- `zip` / `unzip`: full-backup archives
- `ufw`: simplified firewall
- `sqlite3`: reads the world database (whitelist, purge)
- `python3-venv`: builds the Discord bot's virtualenv

### Installed by configurationInitiale.sh

**32-bit architecture** (required by SteamCMD): `dpkg --add-architecture i386`

- `lib32gcc-s1`, `libsdl2-2.0-0:i386`: SteamCMD dependencies
- `steamcmd`: installs and updates the game
- `openjdk-25-jre-headless` (`JAVA_PACKAGE` in `.env`), in
  `/usr/lib/jvm/java-25-openjdk-amd64` (`JAVA_PATH`)

### OS / JDK support matrix (C14)

The installer never assumes the requested `JAVA_VERSION` is carried by the
OS repositories. `install_zomboid_dependencies` calls `resolve_java_package()`
(`data/scripts/lib/jdk_matrix.sh`), which probes each candidate with
`apt-cache policy` and installs the first one that has a candidate, logging
any downgrade. Order is always <requested> → 21 → 17 (deduplicated).

| OS | `openjdk-25-jre-headless` probe | Runtime selected |
|---|---|---|
| Debian 12 (bookworm) | no candidate in the default archive (bookworm carries 17) | 21 when backports/Adoptium expose it, else 17 |
| Ubuntu 22.04 and newer | installed when the archive offers a candidate | 25 when available, else 21, else 17 |
| Any OS, `PZ_JDK_SOURCE=temurin` | Adoptium repository (configure its APT source first) | `temurin-<version>-jre`, exactly as requested |

After `apt-get install`, `verify_java_version()` parses the major out of
`<JAVA_PATH>/bin/java -version` (falling back to `java` on `PATH`) and aborts
the install on mismatch. This checks the OS package runtime, not necessarily the
server JVM: the game launches `PZ_INSTALL_DIR/jre64/bin/java`, bundled or linked
by `linkJvm.sh`. Offline Writing cleanup chooses a separate compatible JDK; see
[Writing requirements](WRITING_TEXT_ONLY.md). Overrides in `.env`: `JAVA_VERSION` (17–25) and
`PZ_JDK_SOURCE` (`debian`|`temurin`). Java is installed only by the installer
run as root. Maintenance never installs Java and never upgrades system
packages; the host's nightly `apt-get update` and `dist-upgrade` do that,
and they update Java too.

**Existing installation**: `install.sh --existing <commit 40 hex>` (run as
root, fetched outside the game account's home) clones the pinned commit —
verified as an ancestor of `origin/main` before anything changes — stages
the root scripts under `/usr/local/libexec/pzmanager`, installs and verifies
the Java package selected from the existing `.env`, and rewrites the
sudoers file with the single reboot rule. See
[Troubleshooting](TROUBLESHOOTING.md#existing-installation-root-helpers-java-sudoers).
Rerun it after every change to `data/scripts/` or `data/setupTemplates/`:
the staged tree is fully replaced, so removed or renamed helpers disappear
from `/usr/local/libexec/pzmanager` instead of lingering there.

---

## User and Permissions

### Dedicated User

**Created by**: `setupSystem.sh [username]` (default: `pzuser`)

**Properties**:
- Home: `/home/<PZ_USER>/`
- Shell: `/bin/bash`
- Groups: `<PZ_USER>` (primary group)

### sudo Permissions

**File**: `/etc/sudoers.d/<PZ_USER>` (generated from template with the actual username)

The [sudoers template](../data/setupTemplates/pzuser-sudoers) defines a single
NOPASSWD command: `/sbin/reboot`. Installation substitutes the configured
username.

---

## Network Configuration

### Firewall (UFW)

**Configured by**: `setupSystem.sh`

**Default rules**:
- Incoming: DENY
- Outgoing: ALLOW

**Open ports**:

| Port | Protocol | Usage |
|------|----------|-------|
| 22/TCP | SSH | Server administration |
| 16261/UDP | Game | Main Project Zomboid port |
| 16262/UDP | Game | Secondary Project Zomboid port |

Game-port configuration and optional TCP RCON are described in
[network ports](SERVER_CONFIG.md#network-ports). The Prometheus metrics port
(`PZ_PROMETHEUS_PORT`, default 9110) is explicitly
**denied** from outside — it binds `0.0.0.0` and exposes player coordinates, so it
must stay reachable on loopback only and must never be forwarded on the router.

**Check**: `sudo ufw status`

---

## Project Zomboid

### Server

**Installed by**: `configurationInitiale.sh zomboid`

**Version**: Build 42. SteamCMD installs the branch selected by
[`STEAM_BETA_BRANCH`](CONFIGURATION.md#steamcmd).

**Location**: `/home/pzuser/pzmanager/data/pzserver/`

**Size**: ~1-2GB

### JVM Configuration

**File**: `/home/pzuser/pzmanager/data/pzserver/ProjectZomboid64.json`

`configureJvm.sh` writes the JVM settings at installation and after each
SteamCMD update. For heap sizing through `PZ_XMX_GB`, applying changes, JVM
options and the shared memory budget, see
[RAM / JVM Configuration](ADVANCED.md#ram--jvm-configuration).

### Server Data

**Location**: `/home/pzuser/pzmanager/Zomboid/`

**Structure**:
```
Zomboid/
├── Server/
│   ├── servertest.ini          # Server configuration
│   ├── servertest_access.txt   # Admins
│   ├── servertest_SandboxVars.lua  # Gameplay parameters
│   └── servertest_spawnregions.lua
├── Saves/
│   └── Multiplayer/
│       └── servertest/         # World saves
├── db/
│   └── servertest.db           # SQLite database (whitelist, bans)
├── Logs/
└── mods/
```

The `servertest*` filenames are derived from the world name `PZ_SERVER_NAME`
(default `servertest`); change that variable and every file above follows. See
[CONFIGURATION.md — World Name](CONFIGURATION.md#world-name).

**Typical size**: 500MB - 5GB (depending on usage)

### Admin User

The installer prepares the first-start secret; see
[Administrator credentials](SERVER_CONFIG.md#administrator-credentials).

### Access model (SteamID whitelist)

Build 42 (≥ 42.13.2) gates access by **SteamID**, not by manual DB rows. With
`Open=false`, only SteamIDs in the `allowedsteamid` table can connect; a player
then registers their own account and password on first login. So you **never**
INSERT a whitelist row by hand — `pzm whitelist add <steamID64>` drives the
server console (`addsteamid`), and the player self-registers. See
[USAGE.md — Whitelist](USAGE.md#whitelist) for the full command set (`add`,
`remove`, `remove-account`, `rename-account`, `purge`).

Access levels are set with `pzm rcon setaccesslevel <name> <level>`, where
`<level>` is one of `admin`, `moderator`, `gm`, `observer`, `priority`, `user`
(plus any custom level, e.g. `Animateur`) — lowercase and case-sensitive. The
built-in `admin` account is excluded from the purge; see
[purge rules](USAGE.md#whitelist).

---

## Systemd Services

**Installation**: Systemd services are automatically installed from templates in `data/setupTemplates/` during server installation.

### zomboid.service Service

**Type**: User service (systemd user)

The [service template](../data/setupTemplates/zomboid.service) is the source of
truth; installation writes `~/.config/systemd/user/zomboid.service`.

The service uses the control FIFO and a dedicated logger. Blocking pre-start
checks enforce the memory budget, closed admission and offline Writing cleanup;
the inactivity purge is non-blocking. Initial access follows the
[admin credential handoff](SERVER_CONFIG.md#administrator-credentials).
Shutdown uses the guarded stop helper to save cleanly.
Systemd hardening limits writable paths; `pz.slice` shares the PZ memory budget
and swap is forbidden. Use `pzm server` for lifecycle operations so its locking
and readiness checks apply.

### zomboid.socket Socket

**Type**: Systemd socket for control pipe

**Template**: [zomboid.socket](../data/setupTemplates/zomboid.socket)
**Installed file**: `~/.config/systemd/user/zomboid.socket`

**Function**: Provides the local control FIFO used to send commands to the server.

### zomboid_logger.service Service

**Type**: Log capture service

**Template**: [zomboid_logger.service](../data/setupTemplates/zomboid_logger.service)
**Installed file**: `~/.config/systemd/user/zomboid_logger.service`

**Function**: Captures server logs from journald and saves them to timestamped files.

### Systemd Lingering

**Enabled for**: `pzuser`

**Effect**: User services start at boot, even if pzuser not logged in

**Command**: `loginctl enable-linger pzuser`

**Check**: `ls /var/lib/systemd/linger/` (should contain `pzuser`)

---

## Automations

### Systemd Timers

**Location**: `~/.config/systemd/user/`
**Templates**: `/home/pzuser/pzmanager/data/setupTemplates/pz-*.service` and `pz-*.timer`

**Configured timers**:

#### pz-modcheck.timer - Mod & server update check (every 5 minutes)

**Schedule**: Every 5 minutes after boot

**Function**:
- Checks Workshop mod updates via RCON `checkModsNeedUpdate`
- Compares the installed build ID with SteamCMD for the configured branch
- Restarts the service for mod updates; build updates run maintenance with
  `--no-reboot`. See [update orchestration](ARCHITECTURE.md#automation).
- Sends Discord notifications

**Locks**: WORLD precedes the shared private maintenance lock; contention skips
the pass for a later timer retry. See [orchestration](ARCHITECTURE.md#automation).

**Logs**: `logs/mod_checks/mod_checks_YYYY-MM-DD.log` (7-day retention)

#### pz-backup.timer - Hourly backup

**Schedule**: Every hour at :14

**Function**:
- Incremental backup with hard links (single-instance `flock`)
- `pz-backup.service`: `CPUQuota=200%` caps its launcher; `dataBackup.sh` runs the copy and prune
  in a transient user scope capped at 200% regardless of game state.
  The live-game CPU mask is relaxed only when the JVM is proven absent
  (inactive, or start-pre with MainPID=0),
  with `Nice=19` and `CPUWeight=10` (game: 1000) to favor the game under contention.
  An ambiguous state retains 200% and the live-game CPU mask; a scope launch failure fails the backup.
  Inherited lock FDs and the waiting parent prevent a concurrent server start;
  cancellation stops the scope as well. The hourly timeout and prune cap remain.
- Retention: GFS — see [CONFIGURATION](CONFIGURATION.md#backups) for tier ages (`BACKUP_GFS_*`)
- Destination: `/home/pzuser/pzmanager/data/dataBackups/`

#### pz-heapcheck.timer - Adaptive memory restart (every ~30 s)

**Schedule**: 30 s after activation, then 30 s after each run (`OnUnitInactiveSec`, so
it never overlaps its own execution or a restart warning).

**Function**:
- Reads the post-major-GC heap occupancy from `logs/zomboid/gc.log`.
- Independently reads resident process memory (sum of RSS across the PZ slice), even without a GC
  log, and triggers the same restart at `PZ_RAM_RESTART_GB` (default 18 GiB).
- When it reaches `HEAP_RESTART_PERCENT` (`.env`, default 95), triggers
  `pzm server restart HEAP_RESTART_DELAY` (default `5m`, with a player warning).
- The heap fills with live map cells that nothing frees at runtime, so a restart
  is the only reclaim. Quiet server = no needless restart. See
  [ADVANCED.md](ADVANCED.md#memory-driven-restart-why-the-server-restarts-on-its-own).

**Service**: `pz-heapcheck.service` (oneshot, `TimeoutStartSec=7200`): a two-hour
overall limit for warnings up to 30 minutes, stop, backup and activation. The
direct backup shares this deadline; it has no separate 2400-second timeout.

#### pz-maintenance.timer - Daily maintenance (4:30 AM)

**Schedule**: Daily at 04:30

**Steps**:
1. Server shutdown with warnings (30min default)
2. Java check: verifies the requested JDK is present (fallback to an already-installed JDK; otherwise maintenance stops — it installs nothing, no system upgrade)
3. PZ server update (SteamCMD)
4. External complete backup (`fullBackup.sh` → Syncthing)
5. Machine reboot (if `REBOOT_ON_MAINTENANCE=true`) or service restart

**Logs**: `/home/pzuser/pzmanager/logs/maintenance/`

#### pz-creation-date-init.timer - Whitelist date init (midnight)

**Schedule**: Daily at 00:00

**Function**: Records newly seen accounts in the external age ledger used by
[the access purge](USAGE.md#automatic-access-purge); existing dates remain
unchanged. See [ledger ownership and initialization](ARCHITECTURE.md#automation).

**View timers**: `systemctl --user list-timers`

---

## File Structure

### Complete Directory Tree

```
/home/pzuser/pzmanager/
├── pzm                               # Unified CLI interface
├── .env                              # Config variables (auto-created, gitignored)
│
├── Zomboid/                          # PZ server data
│   ├── Server/                       # Server config
│   │   ├── servertest.ini
│   │   ├── servertest_access.txt
│   │   ├── servertest_SandboxVars.lua
│   │   └── servertest_spawnregions.lua
│   ├── Saves/Multiplayer/servertest/ # World saves
│   ├── db/servertest.db              # SQLite database
│   ├── Logs/
│   └── mods/
│
├── logs/                             # Operational logs (gitignored)
│   ├── zomboid/                      # Captured server logs
│   ├── maintenance/                  # Maintenance logs
│   └── data_backup.log               # Hourly backup logs
│
├── data/
│   ├── scripts/
│   │   ├── install.sh                # One-line installer (bootstrap)
│   │   │
│   │   ├── core/
│   │   │   └── pz.sh                 # Server management (start/stop/restart/status)
│   │   │
│   │   ├── backup/
│   │   │   ├── dataBackup.sh         # Hourly incremental backup
│   │   │   ├── fullBackup.sh         # Complete backup with external sync
│   │   │   └── restoreZomboidData.sh # Data-only restoration
│   │   │
│   │   ├── admin/
│   │   │   ├── triggerMaintenanceOnModUpdate.sh  # Mod update -> restart; server update -> full maintenance
│   │   │   ├── manageWhitelist.sh    # SQLite whitelist management
│   │   │   ├── resetServer.sh        # Complete server reset
│   │   │   └── performFullMaintenance.sh # Automatic maintenance
│   │   │
│   │   ├── install/
│   │   │   ├── setupSystem.sh        # System config (user, firewall, packages)
│   │   │   └── configurationInitiale.sh  # PZ server install
│   │   │
│   │   ├── internal/
│   │   │   ├── sendCommand.sh        # RCON with output capture
│   │   │   ├── sendDiscord.sh        # Discord notifications
│   │   │   ├── captureLogs.sh        # Journald log capture
│   │   │   ├── configureJvm.sh       # JVM tuning (install + after each update)
│   │   │   ├── checkHeapAndRestart.sh  # Adaptive memory restart (pz-heapcheck)
│   │   │   └── notifyServerReady.sh  # Server startup notification
│   │   │
│   │   ├── discord/                  # Inbound /pzm command bot (Python/discord.py)
│   │   │   ├── bot.py
│   │   │   ├── run-bot.sh
│   │   │   └── requirements.txt
│   │   │
│   │   └── lib/
│   │       └── common.sh             # Sourced by every script (env, logging, locks)
│   │
│   ├── setupTemplates/
│   │   ├── pzuser-sudoers            # Sudo permissions (reboot only)
│   │   ├── zomboid.service           # Systemd service (server)
│   │   ├── zomboid.socket            # Systemd socket (RCON)
│   │   ├── zomboid_logger.service    # Systemd logger
│   │   ├── pz-backup.service/timer   # Hourly backup automation
│   │   ├── pz-modcheck.service/timer # Mod update check automation
│   │   ├── pz-heapcheck.service/timer  # Adaptive memory-driven restart
│   │   ├── pz-maintenance.service/timer  # Daily maintenance automation
│   │   ├── pz-creation-date-init.service/timer  # Whitelist date init
│   │   ├── pz-discord-bot.service    # Inbound /pzm command bot
│   │   └── .env.example              # Environment variables template
│   │
│   ├── pzserver/                     # PZ server installation (~1-2GB)
│   │   ├── start-server.sh
│   │   ├── ProjectZomboid64.json
│   │   ├── java/
│   │   ├── linux64/
│   │   ├── natives/
│   │   └── jre64/                     # Embedded JRE (managed by SteamCMD)
│   │
│   ├── dataBackups/                  # Hourly snapshots (GFS retention: see CONFIGURATION)
│   │   ├── backup_2026-01-12_14h14m00s/
│   │   ├── backup_2026-01-12_15h14m00s/
│   │   └── latest -> backup_2026-01-12_15h14m00s  (symlink)
│   │
│   └── fullBackups/                  # Off-site: one self-contained ZIP per backup
│       └── 2026-01-12_04-30.zip      # config/ (ssh, systemd, data/scripts, .env) + zomboid/ (Saves/db/Server/Lua)
│
├── versionning/                      # Mod-list version tracking
│   ├── sheetVersionning.sh           # Google Sheet sync (key read from .env)
│   ├── Process ajout mods.md         # This server's mod-add specifics
│   ├── V<N>.txt                      # Per-version mod lists (gitignored)
│   └── Mods bugués.csv               # Parked mods (gitignored)
│
├── docs/                             # Documentation
│   ├── QUICKSTART.md
│   ├── USAGE.md
│   ├── CONFIGURATION.md
│   ├── SERVER_CONFIG.md
│   ├── ADVANCED.md
│   ├── DISCORD_BOT.md
│   ├── TROUBLESHOOTING.md
│   ├── PROCEDURE_JOUEURS.md
│   └── WHAT_IS_INSTALLED.md          # This file
│
└── README.md
```

### Disk Space Used

**Minimal installation**:
- System: ~100MB (packages)
- PZ Server: ~1-2GB
- Java: ~300MB

**Initial total**: ~2-2.5GB

**Typical usage after 1 month**:
- Server data: 500MB - 5GB
- Hourly backups: 5-15GB (GFS retention, hardlink-deduped)
- Off-site ZIPs: ~0.5-5GB each (one world + config, compressed; excludes the re-downloadable game install/mods)
- Logs: 100-500MB

**Recommended total**: 50-100GB free disk

---

## Environment Variables

Every path, port, retention and secret lives in **`.env`**, created
automatically from `data/setupTemplates/.env.example` on the first script run.
Nothing is hardcoded: the scripts read the exported `PZ_*`, `BACKUP_*` and
`LOG_*` variables.

```bash
nano ~/pzmanager/.env
```

Every variable is documented — with its default and its trade-offs — in
**[CONFIGURATION.md](CONFIGURATION.md)**, and commented inline in
`.env.example`. They are deliberately not listed a third time here.

> `.env` is only created when it does **not** exist: an update that adds a
> variable never rewrites your file. New variables fall back to their defaults
> (`apply_env_defaults` in `data/scripts/lib/common.sh`), so an old `.env` keeps
> working — copy the new lines from `.env.example` if you want to change them.

---

## Default Configuration

### Project Zomboid Server

**File**: `/home/pzuser/pzmanager/Zomboid/Server/servertest.ini`

Game options and credentials are documented in [SERVER_CONFIG](SERVER_CONFIG.md);
the world name and manager paths are configured in [CONFIGURATION](CONFIGURATION.md#world-name).

---

## System Modifications

### Created/Modified Files

**Global system**:
- `/etc/sudoers.d/pzuser` (sudo permissions)
- `/var/lib/systemd/linger/pzuser` (systemd lingering)

**pzuser user**:
- `~/.config/systemd/user/zomboid.service` (server)
- `~/.config/systemd/user/pz-*.service` and `pz-*.timer` (automations)

**No modification of**:
- SSH configuration (`/etc/ssh/sshd_config`)
- Network configuration (`/etc/network/`)
- Global system services

### Security

**Principle**: Maximum isolation via dedicated user

**Restrictions**:
- pzuser cannot `su` to root
- Only sudo command: `/sbin/reboot` (see sudoers)
- Service runs in user mode (not root)
- No access to sensitive system files

**Firewall**: Active by default with strict whitelist

---

## Uninstallation

Follow the [canonical uninstall procedure](QUICKSTART.md#uninstallation), which
stops timers, bot, services and socket activation before file removal. Account
and data removal remain explicit choices.

---

## References

- **Quick Start**: [QUICKSTART.md](QUICKSTART.md)
- **Usage**: [USAGE.md](USAGE.md)
- **Configuration**: [CONFIGURATION.md](CONFIGURATION.md)
- **PZ Server**: [SERVER_CONFIG.md](SERVER_CONFIG.md)
- **Troubleshooting**: [TROUBLESHOOTING.md](TROUBLESHOOTING.md)
