# Troubleshooting Guide

Guide to resolving common issues with pzmanager.

## Table of Contents

- [Server Won't Start](#server-wont-start)
- [Cannot Connect](#cannot-connect)
- [Server Crashes Regularly](#server-crashes-regularly)
- [Complete Server Reset](#complete-server-reset)
- [Backups Not Working](#backups-not-working)
- [Restore Zomboid Data](#restore-zomboid-data)
- [Discord Notifications Failing](#discord-notifications-failing)
- [Permission Errors](#permission-errors)
- [Insufficient Disk Space](#insufficient-disk-space)
- [Performance Issues](#performance-issues)
- [Getting Help](#getting-help)

## Server Won't Start

### Check Service Status

```bash
# En tant que l'utilisateur du serveur (pzuser par défaut)
systemctl --user status zomboid.service
journalctl --user -u zomboid.service -n 100
```

### Common Causes

**Java not found**
```bash
# B42 uses its own embedded JRE in data/pzserver/jre64/
# (may be a symlink to GraalVM if PZ_GRAALVM_HOME is set — see ADVANCED.md;
#  the real bundled JRE is then kept as data/pzserver/jre64.stock)
# If missing, re-validate the server installation:
pzm admin maintenance now
```

**Permission denied**
```bash
# Check permissions
ls -la ~/pzmanager/data/pzserver/

# Fix if necessary
sudo chown -R $USER:$USER ~/pzmanager
```

**Port already in use**
```bash
# Check ports
sudo netstat -tulpn | grep 16261

# If occupied, kill conflicting process
sudo kill <PID>
```

## Cannot Connect

### Check Firewall

```bash
sudo ufw status verbose
# Should show: 16261/udp, 16262/udp ALLOW  — and nothing else for the game
```

**Open ports manually**
```bash
sudo ufw allow 16261/udp
sudo ufw allow 16262/udp
```

> **Do not open 8766 or 27015.** Those are B41-era leftovers. Verified in
> production on B42 (`ss -lnup` on the JVM's pid): the server listens on
> **16261/udp and 16262/udp only**. RCON-over-TCP is unused here (`RCONPassword`
> is empty — control goes through the `zomboid.control` FIFO), and Steam
> discovery happens over the game port. Opening them adds attack surface for
> services that do not exist.

### Check Server Listening

```bash
ss -lnup | grep -i java     # or: sudo netstat -tulpn | grep java
# Should show java on 16261/udp and 16262/udp only
```

### External Network Test

From another computer:
```bash
nc -vuz YOUR_SERVER_IP 16261
```

### Public Server

- Check NAT/port forwarding on your router
- Check firewall rules from your hosting provider (AWS, OVH, etc.)

### Private Server

- Use direct IP in Project Zomboid
- No need to be in the server browser

## Stop ends in `Failed with result 'timeout'`

The server did not exit before `TimeoutStopSec` (120 s), so systemd killed it.
The timeout alone does not distinguish an unprocessed `quit` from a slow shutdown.

Server control is a FIFO: `ExecStop` writes `quit` into
`data/pzserver/zomboid.control` and the game's console thread reads it.
`KillSignal=SIGCONT` is deliberate — systemd never sends SIGTERM, so if that
`quit` is not processed there is **nothing else** that will stop the server, and
the wait can end in a SIGKILL. A longer deadline helps only when diagnostics
establish shutdown progress; it cannot unblock an unprocessed command.

A successful FIFO write proves submission, not execution.

The service then stays `failed`. `pzm server restart` accepts this state when no
game process remains; see "Server" in [USAGE.md](USAGE.md#server).

### Inspecting the stop

```bash
# Did the game acknowledge ANY console command during the stop?
journalctl --user -u zomboid.service --since "<stop>" --until "<sigkill>" \
  | grep -c 'command entered via server console'
```

Match the stop's own request and completion within the current invocation.
An unrelated command echo does not prove that `quit` ran. Correlate logs with
thread dumps; `logs/zomboid/monitoring.csv` supplies resource context, not proof
that the console or main loop completed a command.

### A server that never finished booting

A positive log frame `f:` proves that the simulation has started. Its absence
is inconclusive: a healthy empty server can remain at `f:0` for hours. On
2026-10-24 this made `pz-modcheck.service` fail every five minutes: the mod
update was detected, but the restart guard kept waiting for a positive frame.

The log counter comes from `IsoWorld.getFrameNo()`, while the dedicated server
has a separate main-loop counter. A Lua initialization marker, the native
`*** SERVER STARTED ****` message, or a console command echo is also insufficient:
they can appear before initialization finishes. Zero players alone cannot
separate an idle server from a stuck boot.

Use a harmless console request through the normal transport:

```bash
./pzm rcon players
```

A native `Players connected (0):` response is valid evidence too. The server
executes `players` in its main loop, after animation-set initialization. The
transport associates the exact command echo and its response with the current
systemd invocation, and rejects an invocation change. An echo without the native
result, a Lua/chat message resembling the result, or a failed request proves
nothing. `wait_for_server_ready` therefore accepts either a positive frame or
this fresh native response; otherwise it continues waiting and refuses the stop
at its deadline.

**Do not infer readiness from boot duration.** Healthy boots on this machine
range from **79 s to 44 min**. Preserve the refusal to stop when the main loop
has not been demonstrated; a longer wait does not make a forced stop safe.
The historical stuck boot of 2026-09-02 is described in
[INCIDENTS.md](INCIDENTS.md#2026-09-02--a-stop-that-could-not-be-executed).

See [console responses and slow shutdown](#réponse-console-et-fermeture-lente)
for the timeout contract and diagnostic captures.

### Catching it before you need the stop

`pz-modcheck` writes a command into the FIFO every 5 minutes and waits for the
answer — a free liveness probe. When the console stops answering,
`logs/mod_checks/mod_checks_<date>.log` records `console muette`, and after
`CONSOLE_SILENT_ALERT_AFTER` consecutive silent passes (default 3, ~15 min) the
Discord webhook is warned that a clean stop is no longer possible.

`pzm server stop|restart` also probes the console before acting and says so
explicitly when it is unresponsive — including that the in-game warnings will not
reach anyone either, since they travel through the same channel.

### Recovering

The SIGKILL means no final save. The hourly snapshot is your restore point
(`pzm backup list`), and with `SaveWorldEveryMinutes=0` that is up to one hour of
world state. Player characters are written more often and usually survive.

## Server Crashes Regularly

### Check Resources

```bash
# Available RAM
free -h

# Disk space
df -h

# CPU load
top
```

### Common Causes

**Insufficient RAM** (< 4GB)
- Reduce MaxPlayers in servertest.ini
- Increase server RAM
- Disable mods

**Full Disk** (< 10GB free)
- Reduce backup retention
- Manually clean old backups

**Too Many Mods**
- Disable mods one by one to identify the issue
- Check mod compatibility

### Analyze Crashes

```bash
# Complete logs of last crash
pzm server status

# System logs
sudo journalctl -xe
```

## Complete Server Reset

Last resort for irreparable world corruption, a complete rules/mods change, or
persistent degraded performance that nothing else fixes.

```bash
pzm admin reset
```

> ⚠️ **Deletes all current data, with no confirmation prompt.** The current
> world is only kept until the reset succeeds; use `pzm backup list` backups to
> go back. `--keep-config` / `--keep-whitelist` preserve configs and player access.

Procedure and options: [ADVANCED.md — Complete Server Reset](ADVANCED.md#complete-server-reset).

## Player Character Won't Load

Symptom: a player connects and is told *"the server cannot load player data"* / asked
to **recreate** a character. This is usually a **load** failure (the character is still
in `players.db`), most often after a mod that adds character data was removed — see the
[mod compatibility procedure](MOD_UPDATES.md). First, restore the missing mod and restart.

If the character row was actually lost/overwritten, restore just that one character
from a backup (no full-world rollback):

```bash
pzm server stop 2m --reason "Restauration perso"   # server MUST be stopped
pzm backup restore-character <name> backup_YYYY-MM-DD_HHhMMmSSs
pzm server start
```

`<backup>` is required (the folder name under `data/dataBackups/`, or a full path). The
player's current character is **overwritten** by the backup's; the stop already makes a
backup, so you can roll back if needed. See [USAGE.md](USAGE.md#backups).

## Backups Not Working

### Backup Refused: Missing World

`BACKUP_WORLD_MISSING` means that `Saves/Multiplayer/<server name>/` or
`db/<server name>.db` is missing from `PZ_SOURCE_DIR`, while the named snapshot
still holds it. Backups and `pzm admin reset` stay refused until it is back.

1. Leave the server stopped: starting it generates a blank world.
2. Check `PZ_SOURCE_DIR` in `.env` and that its disk is mounted.
3. If the data is really lost, [restore](#restore-zomboid-data) the snapshot
   named in the message.

If you want a new world instead, run `pzm server start`. The next backup then
succeeds, and the old world follows normal retention.

### Check Timers

```bash
systemctl --user list-timers
# Should show pz-backup, pz-maintenance, pz-modcheck, pz-heapcheck, pz-creation-date-init
```

**Re-enable timers**:
```bash
systemctl --user enable --now pz-backup.timer pz-maintenance.timer pz-modcheck.timer pz-heapcheck.timer pz-creation-date-init.timer
```

### Check Timer Logs

```bash
journalctl --user -u pz-backup.service -n 20
```

### Manual Test

```bash
# Test hourly backup
pzm backup create

# Check result
ls -la ~/pzmanager/data/dataBackups/
```

### Disk Space

```bash
du -sh ~/pzmanager/data/dataBackups/*
```

If too large, adjust the GFS daily tier or off-site ZIP count in `.env`; see
[retention settings and defaults](CONFIGURATION.md#backups).

## Restore Zomboid Data

### Targeted Restoration (game data only)

**When to use**: Corrupted world, rollback to old save, test old version.

```bash
# List available backups
./data/scripts/backup/restoreZomboidData.sh

# Stop and wait for a proven stopped server before applying
pzm server stop 2m --reason "World restoration"

# Restore specific backup
pzm backup restore data/dataBackups/backup_2026-01-11_14h15m00s

# Or restore latest backup (server must also be stopped)
pzm backup restore data/dataBackups/latest
```

**How it works**:
- Replaces the backed-up directories (Saves, db, Server, Lua) present in the backup;
  other live files (logs, options) stay in place
- The replaced directories are kept only until the restore succeeds; a failure
  puts them back
- Preserves system configuration and scripts

**After a successful restore**:
```bash
pzm server start
```

### Complete Restoration (system + data)

**When to use**: System crash, server migration, complete reconfiguration.

```bash
# List complete backups (one ZIP per backup)
ls -lt ~/pzmanager/data/fullBackups/
```

Complete system restoration requires the root installation helper from a
root-owned, non-replaceable checkout, never a `sudo` script under the manager's
writable home. Pass the full-backup ZIP (legacy directory backups are also
accepted). SSH restoration requires explicit `--restore-ssh`; it is off by default.

The archive is often stored in a folder the game account can modify, so
restoration first copies it (symlink or non-regular source refused) into a
private root-owned staging directory and validates and extracts only that
copy: replacing the original during validation has no effect. The whole
extracted tree (`config/` and `zomboid/`) is then refused if it contains a
link, a special file, or setuid/setgid modes. SSH keys are validated and
copied from that private staging before ownership is handed back to the
manager account. Root never executes, sources, or interprets any file from
the archive (scripts, `.env`, units): the code that runs is the staged
root-owned helper, and copies into the home run under the manager's own
identity.

After installing the trusted helpers, replace `UTILISATEUR` with the manager account:

```bash
sudo /usr/local/libexec/pzmanager/install/configurationInitiale.sh \
  --manager-root /home/UTILISATEUR/pzmanager restore /chemin/backup.zip
```

Optional flags are `--force` and `--restore-ssh`. Start the server only after
restoration succeeds.

**Restores**: systemd services/timers, scripts, .env and Zomboid data; the
sudoers file is regenerated from the template, never taken from the archive.
SSH only with `--restore-ssh`.

#### Brand-new machine: settings the full-backup ZIP does not restore

A complete restoration on a new machine misses three settings from the old
host. Apply them in restoration order:

1. **Before installing the software — Debian `non-free` for SteamCMD.**
   `configurationInitiale.sh` stops the installation when the `steamcmd`
   package has no APT candidate, and it never modifies APT sources itself.
   Enable Debian `non-free` (or Ubuntu `multiverse`) through the OS package
   configuration, then update APT, before running the installer; see the
   prerequisites in [QUICKSTART.md](QUICKSTART.md). The production server
   runs Debian 13. No installer code path pins a Debian release number —
   the Java choice probes APT candidates with fallback (see the OS/JDK
   matrix in [WHAT_IS_INSTALLED.md](WHAT_IS_INSTALLED.md)) — so install
   Debian 13 for a like-for-like restore. QUICKSTART's "Debian 12" line is
   the documented baseline; this section claims no wider support.
2. **After restoration, before the first start — GraalVM.** GraalVM lives
   outside `pzmanager` and is not in the ZIP. If the restored `.env` sets
   `PZ_GRAALVM_HOME` to a path that does not exist on the new machine,
   `linkJvm.sh` keeps the JRE bundled with the game. Install GraalVM as
   described in [ADVANCED.md](ADVANCED.md#graalvm-optional-jit-engine)
   before the first start; the link is re-applied at every start, so a
   server already started on the bundled JRE only needs a restart once
   GraalVM is installed.
3. **After restoration — game/backup CPU sharing.** The three overrides in
   [HOST_ENVIRONMENT.md](HOST_ENVIRONMENT.md#backup-cpu-isolation) are
   stored by systemd in `~/.config/systemd/user.control/`, which
   `fullBackup.sh` does not include: its `DIRS_TO_SYNC` list takes
   `.config/systemd/user` only. Re-run them after the restoration:

   ```bash
   systemctl --user set-property zomboid.service 'AllowedCPUs=0 2-3 8 10-11'
   systemctl --user set-property pz-backup.service 'AllowedCPUs=1 9'
   systemctl --user set-property pz-backup.service CPUQuota=200%
   ```

   These CPU numbers are specific to the production host's topology. Check
   the new machine's topology before applying them; do not copy them
   blindly. The restored `.env` carries `BACKUP_CPU_LIST`, which must match
   the backup CPUs you choose.

### Existing installation (root helpers, Java, sudoers)

On an installation that predates the root helpers — or after any change to
`data/scripts/` or `data/setupTemplates/`, whose staged copies in
`/usr/local/libexec/pzmanager` go stale — refresh them from a pinned commit.
Fetch the installer outside the game account's home first (never execute a
script from that writable home as root), then run it as root with the full
40-hex commit id:

```bash
curl -fsSL https://raw.githubusercontent.com/Rhadamanthe0/pzmanager/<commit-40-hex>/data/scripts/install.sh -o /root/pzmanager-install.sh
sudo PZ_USER=pzuser42 bash /root/pzmanager-install.sh --existing <commit-40-hex>
```

`git` must already be installed: in `--existing` mode the installer refuses
clearly without it and runs no `apt-get` before the commit check below.
The installer clones that commit into a private root-owned temporary
directory and stops without changing anything unless the commit is an
ancestor of (or equal to) `origin/main`. It then stages the root scripts,
reads `JAVA_VERSION`/`PZ_JDK_SOURCE` from the existing `.env`
declaratively (the `.env` is never executed), installs and verifies the Java
package as root, and rewrites `/etc/sudoers.d/<PZ_USER>` with the single
`/sbin/reboot` rule. With `PZ_JDK_SOURCE=temurin` and no APT candidate, it
stops and asks you to declare the Adoptium source as root first; it never
declares a package source itself. It touches neither the game service, the
world, the `.env`, nor the game account's code, and it stops or restarts
nothing. Rerun this after every change to `data/scripts/` or
`data/setupTemplates/`. Without `--existing`, an existing installation is
still refused unchanged.

### Comparison

| Type | Scope | Rollback on failure | Usage |
|------|-------|---------------------|-------|
| `restoreZomboidData.sh` | Game data | ✅ Yes | World/save issue |
| `configurationInitiale.sh restore` | Complete system | ❌ No | System crash, migration |

## Discord Notifications Failing

### Manual Test

```bash
./data/scripts/internal/sendDiscord.sh "Test message"
```

**If no message received**:
1. Check webhook URL in .env
2. Check that webhook still exists in Discord
3. Check that channel hasn't been deleted

### Check Configuration

```bash
cat .env | grep DISCORD_WEBHOOK
# Should not be empty if Discord enabled
```

### Invalid Webhook

- Recreate webhook in Discord (Server Settings → Integrations → Webhooks)
- Copy new URL to .env

## Permission Errors

### Reset Permissions

```bash
# Entire project
sudo chown -R $USER:$USER ~/pzmanager

# Executable scripts
chmod +x ~/pzmanager/data/scripts/*.sh

# SSH (if configured)
chmod 700 ~/.ssh
chmod 600 ~/.ssh/* 2>/dev/null
```

### Invalid Sudoers

Rewrite the file from the current template with the existing-installation
procedure above (`install.sh --existing <commit-40-hex>`, with the real
`PZ_USER`): it validates with `visudo -cf` and publishes atomically, without
running the rest of `setupSystem.sh` (account, packages, firewall, PATH).

## Insufficient Disk Space

### Identify Usage

```bash
du -sh ~/pzmanager/*
du -sh ~/pzmanager/data/*
```

### Clean Backups

```bash
# Manually delete old backups
rm -rf ~/pzmanager/data/dataBackups/backup_YYYY-MM-DD*
rm -rf ~/pzmanager/data/fullBackups/YYYY-MM-DD*

# Or reduce retention (GFS tiers + off-site count)
nano .env
# Modify: BACKUP_GFS_DAILY_DAYS=14   (shorter daily tier)
#         OFFSITE_BACKUP_COUNT=3     (fewer off-site ZIPs)
```

### Clean Logs

```bash
# Delete old logs
find ~/pzmanager/logs -type f -mtime +7 -delete
```

### Purge APT

```bash
sudo apt-get autoclean
sudo apt-get autoremove
```

## Performance Issues

### Significant Lag

**Reduce save frequency**
```ini
# In Zomboid/Server/servertest.ini
SaveWorldEveryMinutes=60  # Instead of 30
```

**Limit players**
```ini
MaxPlayers=16  # Instead of 32
```

**Enable pause if empty**
```ini
PauseEmpty=true
```

### Java Heap Too Small (OutOfMemoryError)

JVM args live in `ProjectZomboid64.json` (the `vmArgs` array), not in the
systemd service. They are written by `data/scripts/internal/configureJvm.sh`, which
re-applies them after every SteamCMD update — edit the script, not the JSON
(a manual JSON edit is overwritten by the nightly maintenance):

```bash
# Simplest: set the heap size in .env, then apply and restart
pzm server stop             # after an agreed warning/stop
nano ~/pzmanager/.env        # e.g. export PZ_XMX_GB=16 on MINIPC
~/pzmanager/data/scripts/internal/configureJvm.sh
pzm server start
```

There is no `-Xms` (removed); `-Xmx` defaults to rounded-up half of physical
RAM capped at 16 GiB unless a valid `PZ_XMX_GB` (2..16) is set. Full model: [ADVANCED.md](ADVANCED.md#ram--jvm-configuration).

> The shared `pz.slice` has a `MemoryMax=20G` hard cap and an Xmx ceiling of 16 GiB,
> leaving4 GiB common headroom (not a reservation) for native memory, bot and PZ tasks. Committed ZGC shmem is
> heap memory, not reclaimable disk cache; RSS minus used heap is not a
> native-memory estimate. A stale `PZ_XMX_GB=20` override must be explicitly
> changed to 16 or lower, then applied while stopped. The startup preflight
> refuses Xmx20/MemoryMax20. This does not repair item-serialization freezes.
> The monitor requests a restart at18 GiB aggregate PZ RSS, but a rapid increase can reach
> the hard cap during the warning or save. `MemoryHigh` is not set.

> **Note:** a `java.lang.OutOfMemoryError: Java heap space` after ~15 h of uptime
> is expected on a large explored map — the heap fills with live map cells that
> nothing can free at runtime. pzmanager restarts the server automatically before
> this (see [ADVANCED.md](ADVANCED.md#memory-driven-restart-why-the-server-restarts-on-its-own)).
> Raising `Xmx` only delays it.

## Getting Help

If the issue persists:

1. **Check logs**: `pzm server status`
2. **Consult docs**: [QUICKSTART.md](QUICKSTART.md), [CONFIGURATION.md](CONFIGURATION.md)
3. **Open an issue** on GitHub with:
   - OS version (Debian/Ubuntu)
   - Relevant logs
   - Configuration (.env without secrets)
   - Steps to reproduce the issue

### Monitoring ZGC and tick frequency

B42 exports `performance{parameter="fps"}` as the current update period in
milliseconds despite its name. The monitor converts a positive finite period
with `1000 / period_ms`; 103 ms means about 9.7 ticks/s, while 617 ms means
about 1.6 ticks/s. An old gauge alone cannot prove that the game still responds:
check fresh frame progression and a console response.

`watchServerStall.sh` compares native log frames and record timestamps within
the same invocation. With connected players, newer records carrying an unchanged
positive frame trigger thread dumps. Automatic recovery requires the main thread
to remain RUNNABLE and burn CPU across the captures. A startup frame `f:0`, no
players or an inconclusive CPU profile does not justify a forced restart.

ZGC's `Major Collection` summary reports the duration of its concurrent cycle,
not a stop-the-world pause. The monitor keeps that cycle duration separate and
uses the longest `Pause` phase belonging to the same major collection for GC
pause alerts. Missing phases mean an unknown pause, never the cycle duration.

The CSV columns and order remain unchanged. New `gc_pause_s` values contain
that measured pause in seconds (empty if unknown). Rows produced before this
correction contained the concurrent cycle duration in this column and must not
be interpreted as game pauses. Historical `srv_fps` values also contained raw milliseconds rather than a
frequency; new rows contain ticks/s to one decimal place. The installed B42
server loop caps at 10 ticks/s, and no FPS alert threshold is introduced.
Historical rows are preserved.

With `STALL_AUTO_RESTART=0`, stallwatch captures diagnostics and requests admin
intervention; it neither announces nor triggers an automatic restart. This
monitoring correction does not repair pathological inventory serialization.


## Réponse console et fermeture lente

`pzm rcon` attend une réponse de la même invocation du jeu pendant au plus
8 secondes après l'écriture FIFO (écriture bornée à 10 secondes). Un écho de
`servermsg players` ne vaut pas une réponse à `players`. Les évènements de
connexion intercalés ne coupent plus la collecte. `PZ_CONSOLE_OUTPUT_TIMEOUT`
peut régler l'attente entre 0 et 30 secondes ; une réponse absente reste
indéterminée et ne prouve pas à elle seule un gel.

Exception : `checkModsNeedUpdate` attend par défaut au plus 30 secondes, car
le contrôle Workshop termine de manière asynchrone. Un réglage explicite de
`PZ_CONSOLE_OUTPUT_TIMEOUT` reste prioritaire. `Checking...` accuse réception
mais seul `Mods updated` ou `Mods need update` confirme le résultat. Un accusé
réception sans statut final reste indéterminé et ne compte pas comme une console
muette ; une absence d'accusé réception conserve la surveillance habituelle.

Lors d'une fermeture qui dépasse 60 secondes, le moniteur capture deux
`Thread.print` bornés à 8 secondes dans `logs/zomboid/stop-stall-*.txt` (0600).
Il sort si l'invocation termine ou change, sans tuer la JVM du jeu ni redémarrer
le serveur ; seul l'outil de diagnostic est interrompu si nécessaire.
Le délai systemd reste de 120 secondes. Sans `jcmd`, le relevé conserve l'état
`/proc` disponible et indique explicitement l'absence du dump. La cause de
l'arrêt V78 du 11 octobre 2026 reste inconnue faute de capture prise alors.

Pour les contrôles de développement, lancer depuis une copie Linux jetable :
`python3 tests/run-isolated.py --results /var/tmp/pz-test-results`. Le runner
crée une seconde copie privée pour les fixtures métier ; les gardes mémoire et
routage sont testés séparément sur le code original. Aucun test ne doit être
lancé dans l'installation active.
