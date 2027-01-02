# Configuration Guide

Configuration of environment variables, backups, and Discord.

## Table of Contents

- [.env File](#env-file)
- [Backups Configuration](#backups-configuration)
- [Discord Integration](#discord-integration)
- [Logs Configuration](#logs-configuration)

For game server parameters, see [SERVER_CONFIG.md](SERVER_CONFIG.md).
For advanced settings, see [ADVANCED.md](ADVANCED.md).

## .env File

**Location**: `.env`

The .env file is automatically created from .env.example on first run.

**Edit**: `nano ~/pzmanager/.env`

### Main Paths

`PZ_USER` determines all other paths. Change it for multiple servers on the same machine.

```bash
export PZ_USER="pzuser"              # Default user
export PZ_HOME="/home/${PZ_USER}"
export PZ_MANAGER_DIR="${PZ_HOME}/pzmanager"
export PZ_DATA_DIR="${PZ_MANAGER_DIR}/data"
export PZ_SCRIPTS_DIR="${PZ_DATA_DIR}/scripts"
```

### Project Zomboid Server

```bash
export PZ_INSTALL_DIR="${PZ_DATA_DIR}/pzserver"
export PZ_CONTROL_PIPE="${PZ_INSTALL_DIR}/zomboid.control"
export PZ_SERVICE_NAME="zomboid.service"
export PZ_SOURCE_DIR="${PZ_MANAGER_DIR}/Zomboid"
```

### World Name

PZ names every file of the save after the world: `db/<name>.db`,
`Server/<name>.ini`, `Server/<name>_SandboxVars.lua`, `_spawnpoints`,
`_spawnregions`. `servertest` is the game's own default.

```bash
export PZ_SERVER_NAME="servertest"
```

The game launcher and management tools share `PZ_SOURCE_DIR` and
`PZ_SERVER_NAME`; INI and SQLite paths are calculated automatically. Remove
obsolete `PZ_INI_PATH` / `PZ_DB_PATH` definitions if they disagree: commands
refuse them before accessing the world, instead of selecting another file.
Stop and status remain available while these obsolete settings are corrected.
After a successful stop, the automatic backup may still refuse this configuration;
the command reports that the server stopped but the backup was not performed.

CLI starts also refuse a different resolved launch configuration in the service
environment. Put shared source, world name, install, control and manager paths in
`.env`; inherited environment settings remain available to offline tools.

Existing installations must refresh the installed
[zomboid.service](../data/setupTemplates/zomboid.service) while stopped, then
run `systemctl --user daemon-reload`. Preserve intentional local settings and
check drop-ins. Custom source, install and control paths must be absolute;
adapt the unit's `ReadWritePaths`, `WorkingDirectory` and the socket's
`ListenFIFO` to match. Keep the manager root read-only; do not widen the sandbox
to bypass a path error.

> ⚠️ **Changing this on an existing server gives you a blank new world.** PZ
> creates the `<new name>` save next to the old one; the previous world stays on
> disk under its own name, intact but ignored — whitelist and characters
> included. To rename an existing world, stop the server and rename its files
> first.

You do **not** need to change it to run several servers on one machine: each
server runs under its own `PZ_USER` with its own `Zomboid/` directory, so they
can all use the default name.

### Network Ports

Change ports when running multiple servers on the same machine.
These ports must match the values in the server's `.ini`.

```bash
export PZ_PORT_GAME=16261             # DefaultPort in servertest.ini
export PZ_PORT_GAME2=16262            # UDPPort in servertest.ini
```

`PZ_PORT_RCON` and `PZ_PORT_STEAM` are retired; they configure neither listeners
nor firewall rules. See [network ports](SERVER_CONFIG.md#network-ports) for the
separate native TCP RCON interface and PZManager's local FIFO transport.

### SteamCMD

```bash
export STEAMCMD_PATH="/usr/games/steamcmd"
export STEAM_APP_ID="380870"
export STEAM_BETA_BRANCH=""          # Default: public branch
```

**Branch selection**: empty uses Steam's `public` branch. Set an explicit branch
only when required by the deployment.

**Available branches**:
- `unstable`: Explicit opt-in branch
- See [SteamDB](https://steamdb.info/app/380870/depots/) for other branches

### Java Runtime

```bash
export JAVA_VERSION="25"
export JAVA_PACKAGE="openjdk-${JAVA_VERSION}-jre-headless"
export JAVA_PATH="/usr/lib/jvm/java-${JAVA_VERSION}-openjdk-amd64"
```

The current JVM configuration targets **Java 25**, including
`-XX:+UseCompactObjectHeaders`. Java 17 and 21 are not supported by the generated
arguments. See [JVM configuration](ADVANCED.md#ram--jvm-configuration) for the
selected runtime and the separate JDK requirements of offline helpers.

**Change version**: modify `JAVA_VERSION` in `.env`. Java is installed only by
the installer run as root; maintenance never installs it. Maintenance checks
that the requested JDK is present, falls back to an already-installed JDK,
and otherwise stops with a message naming the root-run installer.

### Backups

```bash
export BACKUP_DIR="${PZ_DATA_DIR}/dataBackups"
export BACKUP_LATEST_LINK="${BACKUP_DIR}/latest"

# Rétention GFS (grand-père/père/fils) des snapshots hardlinkés locaux
export BACKUP_GFS_HOURLY_HOURS=12
export BACKUP_GFS_SIXHOURLY_DAYS=3
export BACKUP_GFS_DAILY_DAYS=14
export BACKUP_PRUNE_MAX_DELETE=15
export BACKUP_PRUNE_MAX_SECONDS=600
```

Tier thresholds are absolute snapshot ages: 12 hours, then another 60 hours at 6-hour granularity, then another 11 days daily (14 days total).

Local hourly snapshots use **GFS retention** (`prune_gfs` in `dataBackup.sh`), not a flat N-day rotation. Rsync code 23 is always refused; code 24 (vanished files) is accepted only outside strict consistency mode. Consistency requirements are described in [backup usage](USAGE.md#backups):

- **BACKUP_GFS_HOURLY_HOURS**: keep every hourly snapshot for this many hours (default 12)
- **BACKUP_GFS_SIXHOURLY_DAYS**: then keep 1 per 6h up to this many days (default 3)
- **BACKUP_GFS_DAILY_DAYS**: then keep 1 per day up to this many days (default 14); older is deleted
- **Last world and last database**: the most recent snapshot holding a world and the most recent one holding a database are never deleted, whatever their age
- **BACKUP_CPU_LIST**: optional CPU list used by the backup scope while the game runs (empty by default; host policy in [HOST_ENVIRONMENT](HOST_ENVIRONMENT.md)). Ignored when the JVM is proven absent.
- **BACKUP_PRUNE_MAX_DELETE**: max snapshots deleted per run (default 15; 0 = unlimited). Deleting a hardlinked snapshot is hundreds of thousands of `unlink()`, costly even with hardlink deduplication — bounding it per run lets a large backlog drain over several hourly runs without exceeding `TimeoutStartSec` (2400s). The run is also single-instance (`flock`), so a long prune never overlaps the next hourly trigger.

`BACKUP_PRUNE_DRY_RUN=1 data/scripts/backup/dataBackup.sh` previews what would be pruned without deleting. `BACKUP_RETENTION_DAYS` no longer exists: it was read by nothing once GFS retention landed, and has been dropped from `.env.example`.

**BACKUP_PRUNE_MAX_SECONDS** stops starting new deletions after 600 seconds by
default (0 disables the time limit). A deletion already started is completed; before
starting another, the script checks elapsed time and leaves the remainder for
the next run. This works alongside the snapshot-count cap to reduce hourly
timeouts when metadata I/O is slow. It is not a deadline for a single deletion.
Dry-run plans ignore time.

### Exact tile restoration

`pzm backup restore-zone` requires a compatible JDK for every application,
including whole chunks, and for preview when dictionaries differ. It defaults to
the game's `jre64/bin/java` and its sibling `javac`, then `javac` on PATH.

```bash
# Optional overrides; an explicit compiler never silently falls back.
#export PZ_RESTORE_JAVA="/path/to/runtime/bin/java"
#export PZ_RESTORE_JAVAC="/path/to/compatible-jdk/bin/javac"
```

See [restoring exact tile columns](USAGE.md#restore-a-map-zone-build-42) for the
preview, all-floor selection and compatibility checks.

### External Synchronization

```bash
export SYNC_BACKUPS_DIR="${PZ_DATA_DIR}/fullBackups"
export OFFSITE_BACKUP_COUNT=7
```

Each off-site backup is a **single timestamped ZIP** created by `fullBackup.sh`, copied off-site to Google Drive by **rhada-server** (outside this repository). The ZIP holds only the **valuable, non-reconstructible** data — `config/` (`.ssh`, systemd `--user` units, `setupTemplates`, `data/scripts/`, the root `.env`) and `zomboid/` (the latest `Saves`/`db`/`Server`/`Lua` snapshot) — and **excludes** anything re-downloadable (the SteamCMD install + Workshop mods under `data/pzserver`, the local backups themselves, logs, the Discord venv). **OFFSITE_BACKUP_COUNT** keeps the N most recent ZIPs (retention by count, not days; default 7). A ZIP without a world or a database (new server) deletes no earlier ZIP.

**Default: plaintext backups, published in `SYNC_BACKUPS_DIR`.** Without an
AGE recipient, the ZIP is staged in `SYNC_BACKUPS_DIR`, validated, then published
by same-filesystem rename. The warning about absent encryption does not disable
that publication: configuration secrets and SSH keys remain readable in both
temporary and final archives. Atomic final publication does not guarantee that a
later off-site copy ignores temporary files.

If explicitly configured, `AGE_RECIPIENTS` (comma-separated, preferred over
`AGE_RECIPIENT`) enables the existing encryption option and requires `age`.
The plaintext ZIP is then built in private work storage outside
`SYNC_BACKUPS_DIR`; only encrypted staging enters that directory, created with
mode `0600`, before same-filesystem rename publishes `.zip.age`. Encryption
failure publishes nothing. Decrypt before using a ZIP restore command.

### Logs

```bash
export LOG_BASE_DIR="${PZ_MANAGER_DIR}/logs"
export LOG_ZOMBOID_DIR="${LOG_BASE_DIR}/zomboid"
export LOG_MAINTENANCE_DIR="${LOG_BASE_DIR}/maintenance"
export LOG_RETENTION_DAYS=30
```

### Whitelist

```bash
export WHITELIST_PURGE_DAYS=90
```

**WHITELIST_PURGE_DAYS** sets the inactivity threshold for the
[automatic startup access purge](USAGE.md#automatic-access-purge).

### Maintenance

```bash
export REBOOT_ON_MAINTENANCE=true   # true = reboot machine, false = restart service only
```

**REBOOT_ON_MAINTENANCE**: After daily maintenance, reboot the machine (`true`) or just restart the PZ service (`false`).

### Memory / heap restart

```bash
export HEAP_RESTART_PERCENT=95      # restart when post-GC heap reaches this % of -Xmx
export PZ_RAM_RESTART_GB=18         # restart at this aggregate PZ process RSS (GiB, integer 1..19)
export HEAP_RESTART_DELAY="5m"      # player warning before the restart
#export PZ_XMX_GB=16                # integer 2..16; empty = rounded-up half RAM, capped at 16 GiB
```

See [RAM / JVM Configuration](ADVANCED.md#ram--jvm-configuration) for
measurement sources, the shared memory budget, startup checks and OOM limits.
Existing installations must follow the
[migration plan](ADVANCED.md#existing-installation-migration-to-the-20-gib-budget)
to update their installed units.

### Discord (Optional)

```bash
export DISCORD_WEBHOOK=""
```

Leave empty to disable. See [Discord Integration](#discord-integration).

### Discord Command Bot (Optional)

```bash
export DISCORD_BOT_TOKEN=""            # bot token (secret)
export DISCORD_BOT_GUILD_ID=""         # server ID (instant command sync)
export DISCORD_BOT_CHANNEL_ID=""       # allowed channel ID(s), comma-separated
export DISCORD_BOT_ADMIN_ROLE_ID=""    # role allowed to run commands
export DISCORD_BOT_CMD_TIMEOUT=2400    # per-command timeout (seconds)
```

Runs `pzm` commands from Discord via `/pzm …` slash commands. Leave
`DISCORD_BOT_TOKEN` empty to keep it disabled. Install with `pzm install discord`.
Full guide: [DISCORD_BOT.md](DISCORD_BOT.md).

## Backups Configuration

### Hourly Backups

**Script**: `data/scripts/backup/dataBackup.sh`
**Schedule**: Every hour at :14
**Method**: Incremental with hard links (rsync, `--partial` + retry ×3; resource limits in [WHAT_IS_INSTALLED](WHAT_IS_INSTALLED.md#pz-backuptimer---hourly-backup))
**Retention**: GFS — hourly 12h / 1-per-6h until age 3d / 1-per-day until age 14d (`BACKUP_GFS_*`)

**Contents**:
- `Zomboid/Saves/` - World saves
- `Zomboid/db/` - Server database
- `Zomboid/Server/` - Server configuration

**Missing world**: the backup fails, sends an alert and deletes nothing when the
active world or its database is missing while a local snapshot holds it. A new
server that never had a world is still backed up. See
[recovery](TROUBLESHOOTING.md#backup-refused-missing-world).

**In-game save not sent**: the copy is still published and an alert is sent.

**Location**: `~/pzmanager/data/dataBackups/backup_YYYY-MM-DD_HHhMMmSSs/`

### Complete Backups

**Script**: `data/scripts/backup/fullBackup.sh`
**Schedule**: Daily at 4:30 AM (during maintenance)
**Method**: A self-contained archive; see [publication and encryption settings](#external-synchronization).
**Retention**: `OFFSITE_BACKUP_COUNT` most recent (by count, default 7)

**Contents**:
- `config/` — SSH keys, systemd `--user` units, `setupTemplates`, all `data/scripts/` (excludes `.venv/`, `__pycache__/`), and the root `.env` (logs live outside `data/scripts/` and are not backed up; the sudoers file is regenerated from the template on restore, never taken from the archive)
- `zomboid/` — the latest game snapshot (`Saves`/`db`/`Server`/`Lua` = world, players, server config, server-side mod data such as Aegis roles and moderation)
- **Excluded** (re-downloadable/rebuildable): SteamCMD install + Workshop mods (`data/pzserver`), the local backups themselves, logs, Discord venv

**Location**: `SYNC_BACKUPS_DIR` (timestamped archives).
**Off-site**: rhada-server copies the ZIP to Google Drive (outside this repository). The ZIP is the transport format: archiving flattens the hardlinked game snapshot into self-contained files.

### Manual Backup

```bash
# Hourly backup
pzm backup create

# Complete backup
pzm backup full
```

### Restore from Backup

For full-backup ZIPs and privileged restoration, follow
[complete restoration](TROUBLESHOOTING.md#complete-restoration-system--data).

### Adjust Retention

```bash
nano ~/pzmanager/.env

# Modify
export BACKUP_GFS_DAILY_DAYS=7      # shorter daily GFS tier (default 14)
export OFFSITE_BACKUP_COUNT=3        # fewer off-site ZIPs (default 7)
export LOG_RETENTION_DAYS=14         # Logs 14 days
```

**Disk space estimate** (hardlinked snapshots share unchanged files, so only changed data costs space):
- Small server (1-2 players): ~500MB per backup
- Medium server (5-10 players): ~1GB per backup
- Large server (20+ players): ~2GB+ per backup

With GFS retention (~62→82 snapshots) and hardlink dedup: the tree is far smaller than a naive count × size — dominated by the churn between snapshots.

## Discord Integration

Optional notifications for server events.

### Configuration

**1. Create Discord webhook**
- Server Settings → Integrations → Webhooks
- New Webhook
- Name it (e.g., "PZ Server")
- Choose channel
- Copy URL

**2. Configure .env**
```bash
nano ~/pzmanager/.env

# Paste URL
export DISCORD_WEBHOOK="https://discord.com/api/webhooks/1234567890/abcdefghijklmnopqrstuvwxyz"
```

**3. Test**
```bash
./data/scripts/internal/sendDiscord.sh "Test PZ server notification"
```

### Disable Notifications

```bash
# In .env, empty the variable
export DISCORD_WEBHOOK=""
```

### Notified Events

- Server startup
- Server online (RCON ready)
- Server shutdown (with delay)
- Mod updates detected
- Server update available (new build ID on SteamCMD)
- Daily maintenance start
- System reboot

## Logs Configuration

### Zomboid Logs

**Location**: `logs/zomboid/`
**Format**: `zomboid_YYYY-MM-DD_HHhMMmSS_<InvocationID>_<unique>.log`
**Source**: journald (via captureLogs.sh)
**Retention**: `LOG_RETENTION_DAYS` (default: 30 days)

### Maintenance Logs

**Location**: `logs/maintenance/`
**Format**: `maintenance_YYYY-MM-DD_HHhMMmSS.log`
**Content**: Logs from performFullMaintenance.sh
**Retention**: `LOG_RETENTION_DAYS`

### View Logs

```bash
# Status + recent logs
pzm server status

# Real-time logs
journalctl --user -u zomboid.service -f

# Maintenance logs
ls -lt logs/maintenance/
cat logs/maintenance/maintenance_YYYY-MM-DD_HHhMMmSS.log
```

## Configuration Validation

### Check .env Syntax

```bash
bash -n ~/pzmanager/.env
```

### Check sudoers

```bash
sudo visudo -cf ~/pzmanager/data/setupTemplates/pzuser-sudoers
```

### Check timers

```bash
systemctl --user list-timers
```

### Test Backups

```bash
pzm backup create
ls -la ~/pzmanager/data/dataBackups/
```

### Test Discord

```bash
./data/scripts/internal/sendDiscord.sh "Test configuration"
```

## Resources

- [SERVER_CONFIG.md](SERVER_CONFIG.md) - Game server configuration
- [ADVANCED.md](ADVANCED.md) - Advanced settings and optimizations
- [TROUBLESHOOTING.md](TROUBLESHOOTING.md) - Troubleshooting
