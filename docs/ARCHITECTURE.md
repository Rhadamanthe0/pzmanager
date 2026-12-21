# Architecture

How the **code** is organised and why. For what ends up installed *on the
machine* (packages, units, firewall), see
[WHAT_IS_INSTALLED.md](WHAT_IS_INSTALLED.md).

## Contents

- [Repo layout](#repo-layout)
- [Dispatcher and script layers](#dispatcher-and-script-layers)
- [Configuration](#configuration)
- [Server control is a FIFO, not RCON-over-TCP](#server-control-is-a-fifo-not-rcon-over-tcp)
- [Automation](#automation)

## Repo layout

At the root: `pzm` (dispatcher), `.env` (live config + secrets, gitignored), `logs/` (gitignored), `versionning/` (mod-list ledger + `sheetVersionning.sh`; the `V*.txt` and `Mods bugués*.csv` inside are gitignored), `docs/`, `Zomboid/`. Everything else lives under `data/`: `scripts/` (all the code, plus the bootstrap `install.sh`), `setupTemplates/`, `pzserver/`, `dataBackups/`, `fullBackups/`.

## Dispatcher and script layers

`pzm` (root) parses the command and `exec`s into `data/scripts/<layer>/`:
- `data/scripts/core/pz.sh` — server lifecycle (start/stop/restart/status), player warnings, reason/automatic/silent handling.
- `data/scripts/admin/` — maintenance, reset, whitelist, mod-update trigger, creation-date init.
- `data/scripts/backup/` — incremental (`dataBackup.sh`) and full/sync (`fullBackup.sh`) backups, restore.
- `data/scripts/install/` — `setupSystem.sh` (apt, user, systemd units, sudoers) and `configurationInitiale.sh` (SteamCMD install, config).
- `data/scripts/internal/` — helpers not called directly by users: `sendCommand.sh`, `sendDiscord.sh`, `captureLogs.sh`, `configureJvm.sh`, `notifyServerReady.sh`.
- `data/scripts/discord/` — **inbound** Discord command bot (Python/discord.py): `bot.py` exposes a `/pzm …` slash-command group mirroring the dispatcher (`server`/`backup`/`whitelist`/`admin`/`install` subgroups + `rcon`/`discord`/`help`); every subcommand builds a fixed argv and runs `pzm` via `subprocess` (never a shell → "pzm only", no injection). Output comes back as one message (inline code block, or a `pzm-output.txt` attachment when it exceeds one block). **Batch**: an `on_message` handler runs a pasted message whose every content line is `pzm …` line-by-line (sequential, same `run_lock` as the slash commands), deletes the source message, and posts one recap; an invalid line rejects the batch without executing commands, but the source message is still deleted (see [batch rules](DISCORD_BOT.md#batch-run-several-commands-at-once)). Concurrent invocations (slash or batch) **queue** on `run_lock` (asyncio FIFO) rather than being rejected — a batch shows "en file d'attente…" until its turn. `run-bot.sh` sources `.env` and execs the venv Python; `requirements.txt` declares its dependencies. Installed by `data/scripts/install/setupDiscordBot.sh` (`pzm install discord`), which builds the gitignored `.venv` and enables `pz-discord-bot.service`. Distinct from the outbound `sendDiscord.sh` webhook.
- `data/scripts/lib/common.sh` — sourced by every script: `source_env`, `die`/`log`, directory helpers, and the **maintenance lock** (`try_acquire_maintenance_lock`) shared across `pz.sh`, modcheck, and maintenance to serialize conflicting operations.

## Configuration

All paths, ports, retention, the Discord webhook and the Google service-account key live in `.env` **at the repo root** (gitignored, chmod 600). `source_env` auto-creates it from `data/setupTemplates/.env.example` on first run. The root defaults to `PZ_MANAGER_ROOT`, derived from the code location; callers may supply an explicit root to `source_env`. Never hardcode paths — read them from the exported `PZ_*`, `BACKUP_*`, `LOG_*` variables.

### The Google Sheets key has no file

`versionning/sheetVersionning.sh` reads `GOOGLE_SERVICE_ACCOUNT_JSON_B64` (base64 of the whole service-account JSON) and `SHEET_VERSIONNING_ID` from `.env`, decodes the key into a chmod-600 temp file it deletes on exit. There is deliberately no `.json` key on disk, and the spreadsheet ID is not in the (now versioned) script.

## Server control is a FIFO, not RCON-over-TCP

This is the central, non-obvious design:
- `zomboid.socket` (systemd) creates a named-pipe FIFO at `data/pzserver/zomboid.control`.
- `zomboid.service` launches `start-server.sh` with **stdin bound to that FIFO** (`<> .../zomboid.control`).
- Sending a server command = writing a line to the FIFO. `sendCommand.sh` does this, then scrapes the **command output back out of journald** (matching `command entered via server console`). `pzm rcon` is a thin wrapper over `sendCommand.sh`.
- `ExecStop` writes `quit` to the pipe for a clean shutdown.
- `zomboid_logger.service` (`captureLogs.sh`) runs alongside and persists logs.
- Initial admin access follows the [credential handoff](SERVER_CONFIG.md#administrator-credentials).

## Automation

All timers are systemd `--user` units.
- `pz-backup.timer` — hourly incremental hardlinked snapshots (`dataBackup.sh`).
  **Its in-game `save` is the only periodic game save: preserve it.**
  `SaveWorldEveryMinutes=0` avoids repeated synchronous main-loop stalls; the
  director accepted a **one-hour RPO** after an unclean death. A clean stop still
  saves. Each snapshot is complete and independent; pruning hardlinks does not
  alter another snapshot. A `flock` on the private `backup.lock`, opened with a
  dynamic descriptor, serializes runs. See [backup configuration](CONFIGURATION.md#backups)
  for consistency, rsync, retention and off-site archives;
  [installed timer policy](WHAT_IS_INSTALLED.md#pz-backuptimer---hourly-backup)
  for resource limits, [host policy](HOST_ENVIRONMENT.md) for CPU placement, and
  [incidents](INCIDENTS.md) for historical measurements. The off-site ZIP carries
  non-reconstructible configuration and game data; restore uses the
  [trusted root helper](TROUBLESHOOTING.md#complete-restoration-system--data).

- `pz-modcheck.timer` — checks mod and configured game-branch updates. Mods
  trigger a short-delay service restart so the game downloads Workshop updates
  at boot. Build updates trigger maintenance (system/game update, JVM tuning)
  with `--no-reboot`: the service restarts, never the machine on this path.
  The reason names updated mods when that information is available.
  The check acquires the world lock before the maintenance lock and keeps it through the restart or maintenance; child scripts inherit it. If a backup or another world operation holds it, the pass logs `World operation in progress - skipping` and exits successfully. The next timer pass retries, so ordinary contention does not produce a systemd failure alert.
- `data/scripts/internal/listOutdatedMods.sh` — names the mods whose Steam copy is newer than the local one. The console command `checkModsNeedUpdate` only answers with a global status and **never names the mod**, so this compares `timeupdated` in `steamapps/workshop/appworkshop_108600.acf` (section `WorkshopItemsInstalled` only — `WorkshopItemDetails` repeats the same IDs) against `time_updated` from Steam's `ISteamRemoteStorage/GetPublishedFileDetails` (no API key needed), which also returns the human-readable title. Empty output = unknown → the caller falls back to the generic reason rather than announcing a wrong list.
- `pz-maintenance.timer` — daily 04:30; `performFullMaintenance.sh` stops the server, verifies the requested JDK (fallback to an already-installed JDK, otherwise it stops; it installs nothing — Java is installed by the root-run installer, and the host's nightly update handles package upgrades and Java updates), runs `steamcmd +app_update … validate`, **re-applies JVM tuning**, syncs, **`git fetch -p` + `git pull --ff-only` of pzmanager itself** (only on `main`, non-blocking — a diverged or locally modified checkout is logged, never merged), and reboots the machine unless `--no-reboot` is passed or `REBOOT_ON_MAINTENANCE=false`. A requested machine reboot always happens: after a failed step or an unproven stop (for example a game process that is still running), the machine still reboots; the service-restart fallback runs only if `sudo /sbin/reboot` is refused. A held world or maintenance lock postpones the maintenance for up to 30 minutes; after that delay the machine reboots without maintenance. In service-only mode, a held lock still skips the maintenance. When a `sudo /sbin/reboot` is accepted, `performFullMaintenance.sh` writes the unit's `INVOCATION_ID` to `$XDG_RUNTIME_DIR/pzmanager/maintenance.reboot_owner`. Any other failure (`.env` is missing or invalid, the process is killed, or sudo refused the reboot) leaves the unit failed; its `ExecStopPost` (`lib/maintenance_reboot_guard.sh`) then reboots the machine after the same lock grace, without any maintenance work. Exception (decision 370): when the shared `pz.slice` memory budget is refused, there is no maintenance and no machine reboot — the guard re-runs the real `shared_memory_budget.py check` (in the unit's cgroup, as for the `ExecStartPre`) and, on refusal, writes the fixed journal line `Maintenance PZ non faite : budget memoire partage pz.slice refuse, pas de redemarrage machine` followed by ` — ` and the refusal reason, in both reboot modes, without waiting for locks and without notifying. The guard does not reboot when the unit succeeded, when the marker holds its own invocation, or when `REBOOT_ON_MAINTENANCE=false`; in the budget case it writes only the fixed line and stops. A `.env` missing or rejected before being read counts as the default `true`; a read `.env` with `REBOOT_ON_MAINTENANCE=false` is honoured even if another key is invalid. The Discord notice is best effort: with a refused budget, `sendDiscord.sh` is stopped by the same budget guard, so the fixed journal line and the failed unit are the only signals. Existing installs get the `ExecStopPost` by re-running `pzm install budget` (its `pz-maintenance.service` drop-in carries it) or by re-copying the unit template. It no longer triggers the inactive-access purge — that moved to `zomboid.service`'s `ExecStartPre` (see gotchas).
- `pz-creation-date-init.timer` — midnight; feeds the **account-age ledger** used by the inactivity purge. `creationDateInit.sh` appends one line per newly-seen account to `WHITELIST_LEDGER` (`data/whitelistLedger.csv`, `username;steamid;created_at`, chmod 600, gitignored). It lives **outside the world DB on purpose**: the DB is recreated by every wipe, and the `created_at` column this script used to fill **never existed** (no `ALTER TABLE` anywhere) — so from install until 2026-08-19 the timer was a guaranteed no-op and the purge fell back to a branch that treated *any* never-connected account as inactive regardless of age. Rules: `created_at` is written **only on first sighting** and never modified; no line is ever deleted (a returning player keeps his real age); a never-connected account **absent from the ledger is never purged** (unknown age -> abstain); on first population `created_at` = `lastConnection` when set, else now (both under-estimate age, so they delay a purge — the safe direction). `lastConnection` is deliberately **not** duplicated: `resetServer.sh` re-injects it into the new DB at wipe time (verified — oldest date in DB 2026-06-19 predates the 2026-08-05 world recreation). The script is **read-only on the DB**, so it runs fine with the server up; `purgeInactivePlayers.sh` calls it before deciding, so an account restored by a wipe is registered before being judged — except at the confined server start, where `data/` is read-only (`ProtectSystem=strict`): the purge then skips the update, says so in the journal, and leaves it to the midnight timer and `manageWhitelist.sh`; accounts absent from the ledger remain spared (unknown age). The ledger sits in `data/` (untouched by `pzm admin reset`) and is in `fullBackup.sh`'s `DIRS_TO_SYNC` — the incremental snapshots only cover `Zomboid/`.
- `pz-heapcheck.timer` — requests preventive restarts from post-major-GC heap
  pressure or aggregate process `VmRSS` across `pz.slice`, including mapped file
  pages. A private cooldown prevents duplicate requests; a failed request clears
  it for retry. This does not guarantee a save before OOM. Thresholds, accounting,
  cache exclusions and heap tuning belong to the [memory model](ADVANCED.md#ram--jvm-configuration).
