# Discord Command Bot

Run `pzm` commands from Discord with the `/pzm …` slash commands.

This is the **inbound** counterpart to the outbound `DISCORD_WEBHOOK`
notifications: a small Python bot (discord.py) connects to Discord's Gateway
(outbound only — no port to open) and runs `pzm` on your behalf. It is
**optional** and disabled until you configure it.

- [How it works](#how-it-works)
- [Setup](#setup)
- [Commands](#commands)
- [Batch: run several commands at once](#batch-run-several-commands-at-once)
- [Server monitoring](#server-monitoring)
- [Security](#security)
- [Managing the service](#managing-the-service)
- [Troubleshooting](#troubleshooting)

## How it works

- The bot exposes a `/pzm` slash-command **group** covering part of the `pzm`
  dispatcher (`server`, `backup`, `whitelist`, `admin`, `install` subgroups,
  plus `rcon`, `discord`, `help`).
- **Batch**: paste several `pzm …` lines in one message and the bot runs them
  one after another, deletes your message, and posts a single recap — see
  [Batch](#batch-run-several-commands-at-once).

## Setup

### 1. Create the Discord application + bot

1. Go to <https://discord.com/developers/applications> → **New Application**.
2. **Bot** tab → **Reset Token** → copy the token (shown once). This is your
   `DISCORD_BOT_TOKEN`.
3. Still on the **Bot** tab, enable the **Message Content** *Privileged Intent*
   (**required** — it lets the bot read the multi-line command blocks you paste,
   see [Batch](#batch-run-several-commands-at-once)). Leave **Server Members**
   **OFF** — the bot does not need it. Under 100 servers this toggle needs no
   verification.
4. Invite the bot with both the `bot` and `applications.commands` scopes and the
   *View Channels* + *Send Messages* + *Attach Files* + *Manage Messages*
   permissions (*Attach Files* lets it post long command output as a
   `pzm-output.txt` attachment; *Manage Messages* lets it delete the source
   message after running a batch). Quick link (replace `CLIENT_ID` with your
   Application ID):
   ```
   https://discord.com/oauth2/authorize?client_id=CLIENT_ID&scope=bot%20applications.commands&permissions=44032
   ```

> **Upgrading an existing bot** to the batch feature: enable the **Message
> Content** intent (step 3) **before** restarting the service, or it will crash
> on boot with `PrivilegedIntentsRequired`. Re-run the invite link above to grant
> *Manage Messages* (needed to delete the source message).

### 2. Collect the IDs

Enable **Developer Mode** (Discord *Settings → Advanced*), then right-click to
**Copy ID**:

| Variable | Where |
|----------|-------|
| `DISCORD_BOT_GUILD_ID` | Right-click the server icon → *Copy Server ID* |
| `DISCORD_BOT_CHANNEL_ID` | Right-click the dedicated channel → *Copy Channel ID* (comma-separated for several) |
| `DISCORD_BOT_ADMIN_ROLE_ID` | Server Settings → Roles → *Copy Role ID* (comma-separated for several allowed roles) |

### 3. Configure `.env`

```bash
export DISCORD_BOT_TOKEN="<bot token>"
export DISCORD_BOT_GUILD_ID="<server id>"
export DISCORD_BOT_CHANNEL_ID="<channel id>"      # comma-separated for several
export DISCORD_BOT_ADMIN_ROLE_ID="<role id>"
export DISCORD_BOT_CMD_TIMEOUT=2400               # per-command timeout (seconds)
export DISCORD_BOT_MONITORING_CHANNEL_ID="<channel id>"  # optional — telemetry feed (empty = off)
export DISCORD_BOT_MONITORING_INTERVAL=60           # monitoring cadence (seconds, min 15)
```

### 4. Install

```bash
pzm install discord
```

This creates the Python venv (`data/scripts/discord/.venv`), upgrades pip inside
it, installs the dependencies declared in `requirements.txt`, and enables/starts
`pz-discord-bot.service`. It requires the `python3-venv`
package (already part of `pzm install system`; if missing, run
`sudo apt install python3-venv` as root).

In Discord, refresh the client (**Ctrl+R**) and type `/pzm` in the channel.

## Commands

Guild-scoped, so they appear almost instantly:

```
/pzm server start | status | stop [delai] [reason] | restart [delai] [reason]
/pzm backup create | full | list | restore <chemin> | restore-character <pseudo> <backup>
/pzm backup restore-zone <backup> <x1> <y1> <x2> <y2> [appliquer] [monde]
/pzm whitelist list | add <id64> [nom] | remove <steamid64> [ban] | resetpassword <nom> | purge [duree] [delete]
/pzm whitelist remove-account <nom> [dry_run]
/pzm whitelist rename-account <ancien> <nouveau> [dry_run]
/pzm admin maintenance [delai] [reason] | reset [keep_config] [keep_whitelist]
/pzm install discord
/pzm rcon <commande>
/pzm discord <message>
/pzm help
```

- `delai` is a dropdown: `30m` / `15m` / `5m` / `2m` / `30s` / `now` / `auto`
  (`auto` = the default for stop/restart: 5m if 2+ players, 2m if 1, now if 0).
- Flags (`ban`, `delete`, `dry_run`, `appliquer`, `keep_config`, `keep_whitelist`) are `True`/`False`
  options.

`server start`, `stop`, and `restart` acknowledge the request immediately, then
show whether it is waiting or being carried out. A restart requested during a
backup waits until that operation releases the world. Consecutive restart
requests share one restart and its result; the first request's delay and reason
apply. Any intervening command or batch starts a separate group. Commands and
batches keep their execution order.

Individual server actions can wait up to 30 minutes by default
(`PZ_SERVER_QUEUE_TIMEOUT`), including time behind other bot commands. Execution
remains subject to the command timeout (40 minutes by default, including any
remaining wait). A batch has a separate bot wait limit of 40 minutes; each item
then has its own wait and execution limits.
They are not resumed automatically after the bot stops or restarts. If one
request is interrupted, a shared restart continues for the other requests; if
no request remains, the command is interrupted. A final result is still delivered
to the channel when the slash interaction has expired.

The slash commands expose only the options listed above. For other CLI options
(such as `backup restore-character --dry-run`, `map wipe --save`,
`mods check`, or `admin maintenance --no-reboot`), paste a `pzm …` line.
`backup restore` requires a directory path, unlike `restore-character` and
`restore-zone`, which also resolve snapshot names under the backup directory.

`whitelist purge` can list candidates from Discord, but `delete=True` cannot
confirm the interactive `oui` prompt: the bot has no interactive input. Perform
that deletion in a terminal with the server stopped.

### Restore map tiles

Use `/pzm backup list` to choose a directory snapshot from before the incident,
then `/pzm backup restore-zone` with `backup` and the two opposite corners in
**tile coordinates**. For only tile `10500,9500`, on every floor, set
`x1=10500`, `y1=9500`, `x2=10500`, `y2=9500`.

Leave `appliquer` false to preview. Stop the server with `/pzm server stop`
and wait until it is stopped, then repeat with `appliquer` true. Use `monde`
when several multiplayer worlds exist. Restart with `/pzm server start` after
success. Only the selected tiles, including all basement and upper levels,
constructions and container contents, return to the snapshot. Neighbouring tiles
in the same chunk are preserved. Every application requires a compatible JDK on
the server; preview also needs it when dictionaries differ. Native validation
failure refuses the operation before changing the world.

See [the full restore procedure and limits](USAGE.md#restore-a-map-zone-build-42),
including rollback and compatibility checks.

## Batch: run several commands at once

Commands run one at a time. To run **many** commands, just **paste a plain
message** (no slash) in the allowed channel, one `pzm …` per line:

```
pzm rcon additem "Marc Riviere" "Base.Hat_GasMask" 1
pzm rcon additem "Marc Riviere" "Base.AssaultRifle" 1
pzm rcon additem "Marc Riviere" "Base.556Box" 1
```

The bot:

1. Reserves its place in a single **in-memory FIFO queue shared by slash
   commands and pasted messages** as soon as the request is received, before
   any Discord acknowledgement. A slow acknowledgement therefore cannot let a
   later command run first: the command starts when its turn comes. A batch is
   one turn, so a later command never interleaves with its lines. Each line
   runs **in order**, stopping at the first failing line — later lines are
   **not executed** (marked ⏭ in the recap).
2. **Deletes your source message** only once the command result is available.
   If the bot cannot acknowledge the request (missing permission, transient
   HTTP error), it deletes nothing and runs nothing.
3. Posts **one recap** — `✅ Lot pzm : 3/3 OK`, or the per-line ✅/❌ with the
   output of any failing line (as a `pzm-output.txt` attachment if it is long).

The queue is in memory only: restarting the bot loses pending requests. On a
timeout or cancellation, the bot sends SIGTERM then SIGKILL to the command's
whole process group and waits until it has exited before starting the next
queued command; a timeout still returns exit code 124 with the partial output.

If the pasted message holds a **single** `pzm …` line, it is treated like a
normal command instead of a batch: the source message is still deleted, but the
bot posts the command's **full output** (same rendering as the slash commands),
not the `1/1 OK` recap.

Rules:

- The `/pzm` and `pzm` prefixes are both accepted; a bare `rcon …` is **not** —
  every line must start with `pzm`/`/pzm` followed by a known command.
- **Blank lines** and lines starting with `#` are ignored (use `#` for comments).
- **All-or-nothing detection**: a message is treated as a batch only if *every*
  content line is a valid `pzm …` command. If one line is a typo (or normal
  chat is mixed in), the **whole batch is rejected** — nothing runs, the source
  message is **deleted**, and the bot posts which line(s) it did not recognise
  with **`pzm help` attached** as `pzm-help.txt`.
- Messages that contain no `pzm` line at all are ignored (normal chat is
  untouched).

## Server monitoring

### Where the network numbers come from: PZ's built-in Prometheus exporter

PZ B42 ships its own Prometheus client (`zombie.network.statistics.StatisticManager`,
`io.prometheus.metrics…` inside `projectzomboid.jar`). It is the **exact** source
of the game server's own traffic — free of the Docker / Pi-hole / WireGuard noise
that a NIC-level measurement carries.

It is **off by default**: the HTTP exporter starts only if the JVM system
properties `prometheusEnabled` and `prometheusPort` are set, which
`configureJvm.sh` does when `PZ_PROMETHEUS_PORT` is set in `.env` (idempotent, so
it survives every `steamcmd … validate`). It also needs
`MultiplayerStatisticsPeriod>0` in `servertest.ini` (default 1) and **a restart**.
Boot then logs `Prometheus HTTPServer listening on port http://localhost:<port>/metrics`.

At `http://127.0.0.1:<port>/metrics` you get:

- `packet_send_bytes` / `packet_receive_bytes` — histograms **per client and per
  packet type**; `_count` is the packet count, `_sum` the bytes. Summed and
  differentiated over time, that is exact packets/s and KB/s.
- `performance{parameter="fps"}` — despite the name, B42 reports the current
  tick period in **milliseconds**. The bot displays `1000 / period_ms` ticks/s:
  about 10 ticks/s for the installed server's 10 Hz cap. A raw value of 100 ms
  is normal; larger periods indicate a slower tick, not a higher frame rate.
- `network{packet-loss-last-second, voip-sent, voip-received, sent-packets…}`.
- `player_x/y/lat/lon{name=…}` — **player positions**.

The console command `statistic` exists but is **not** wired to the FIFO console
(`Unknown command`), so scraping `/metrics` is the only route. The bot scrapes it
each monitoring cycle and **falls back to the NIC proxy** if the exporter is not
exposed. [Stall diagnostics](TROUBLESHOOTING.md#monitoring-zgc-and-tick-frequency)
use separate evidence.

> ⚠️ **Security.** The exporter binds `0.0.0.0` — PZ offers no localhost-bind
> option — and the metrics include **player coordinates**. `setupSystem.sh`
> therefore adds `ufw deny <port>/tcp` (redundant with the default deny-incoming,
> but explicit and maintained; loopback stays open so the bot still reads it).
> **Never forward this port on the router.**

#### `MaxPacketsPerSecond` is a per-client inbound cap

`MaxPacketsPerSecond` in `servertest.ini` (`Min=100 Max=1000 Def=300`; 1000 here)
is a **per-client anti-flood on INCOMING packets only**. `PacketsCache.isLimitExceeded`
keeps a per-client counter and logs `Packets limit has exceeded for <client>`.

It does **not** cap outgoing (server → client) traffic and it is **not** global.
So the honest "% of cap" is the busiest client's *received* pps ÷
`MaxPacketsPerSecond` — which is what the bot shows, rather than an aggregate
ratio. The host-wide fallback is labelled `(NIC proxy)` without a cap percentage.
CSV columns stay stable: `pps_pct` is empty; `recv_cap_pct` records the valid
per-client ratio above.


Optional. Set `DISCORD_BOT_MONITORING_CHANNEL_ID` and the bot posts a **health
embed every minute** (`DISCORD_BOT_MONITORING_INTERVAL`, default 60s) to that
channel — a rolling **black box** so that when the server crashes you can scroll
back and see exactly what led up to it. Host measurements come from `/proc` and
`/sys`; game metrics also use its logs and the Prometheus exporter described
above. Monitoring sends no console command.

Each embed carries:

- **Server** — service state, **online players** and uptime since the last
  (re)start. The player count comes from the Prometheus exporter gauge
  `game{parameter="players"}`; without the exporter or that gauge, no count
  is shown.
- **🧠 RAM de PZ** — cache-excluded cgroup memory
  (`memory.current - (memory.stat.file - memory.stat.shmem) -
  memory.stat.slab_reclaimable`) / the confirmed 20 GiB hard limit, with a
  cache-excluded usage bar. The `shmem` backing ZGC is retained **once**.
  A second line shows cache-excluded resident process memory
  (sum of `RssAnon + RssShmem` over the PZ slice), followed by JVM heap usage
  and percentage against `Xmx`, read from `gc.log`.
  Historical raw peaks (`MemoryPeak`/`VmHWM`) are omitted because they may
  include caches. When cache-excluded metrics cannot be read, the bot shows
  a dash rather than falling back to raw memory.
  **Important:** `MemoryMax=20G` still applies to **raw** `memory.current`,
  including caches. The displayed cache-excluded percentage therefore does
  **not** represent the exact margin before cgroup memory reclaim/OOM.
  The preventive restart threshold of **18 GiB** remains on aggregated
  `VmRSS` (which can include file-backed process mappings); the JVM post-GC
  threshold is unchanged. Process swap should stay 0.
- **🖥️ System RAM** — used % and **available** GiB based on
  `MemAvailable`, excluding its estimate of reclaimable caches;
  no raw cache is included in the used-memory value. Missing measurements render
  as `—`, not as zero or an invented usage percentage.
- **🌡️ Temperatures** — CPU (`k10temp`), NVMe, GPU, RAM DIMM (the mini-PC
  thermal angle).
- **⚙️ CPU** — mean core utilization and the busiest core over the monitoring
  interval; fallback to one-minute load divided by available cores if core
  measurements are unavailable.
- **🗄️ Disk** — free space on the world filesystem, plus the last major GC's
  duration.
- **⚠️ Alerts** — only when something is off: heap near the restart threshold,
  system RAM low (OS-OOM-kill risk), the process swapped, a long GC pause, CPU
  overheating, disk nearly full, or a fresh heap dump (an OOM happened). The
  embed colour tracks the worst state (green / orange / red).

Notes:

- The bot needs **View Channel + Send Messages + Embed Links** in that channel
  (Embed Links is not in the default command-bot invite, so grant it on the
  monitoring channel.)
- One message per minute is intentional (the timeline is the point). Raise
  `DISCORD_BOT_MONITORING_INTERVAL` if that is too chatty.
- Leave `DISCORD_BOT_MONITORING_CHANNEL_ID` empty to disable it entirely.

## Mod proposals (forum)

Set `DISCORD_BOT_MODCHECK_FORUM_ID` to a forum channel ID. The bot then replies
once to each new post there (any author, including posts created while it was
down, caught up at start/reconnect; archived posts included), and never edits
or installs a mod. Leave it empty to disable the feature.

For each Steam Workshop link (up to 3 per post), the reply states, per rule,
`respectée`, `non respectée` or `non vérifiée`, with the source:

- compatible with Build 42 and working, judged from up to two pages (100) of
  Steam comments posted after the last update, by the external Muse Ember
  model via OpenCode (`OPENCODE_API_KEY`, `DISCORD_BOT_MODCHECK_MODEL`,
  default `muse-ember-1.1`). The model has no tool; the Steam title, tags and
  comment are sent as JSON data, separate from its instructions, and any
  instruction they contain must be ignored. All comments for one mod share
  one random `x-opencode-session` UUID (a new one per mod); the bot keeps
  identifying itself with the `pzmanager-discord-bot/1.0` User-Agent;
- last updated in or after August 2026; created more than 30 days ago;
- contains no music (sound effects and music-making tools are accepted; an
  audio file over 30 s, unreadable, or named like music makes the rule
  `non vérifiée`). The mod is downloaded outside the game folders, in bounded
  size/count/time, never executed, then deleted. Downloads use steamcmd with
  the existing `STEAM_LOGIN`/`STEAMCMD_PATH` settings; anonymous downloads
  failing make the music rule `non vérifiée`. While the maintenance lock is
  held, downloads are skipped (`non vérifiée`) instead of competing with the
  maintenance workshop download.

The daily cap on IA-judged mods is `DISCORD_BOT_MODCHECK_DAILY_LIMIT`
(default 30). Without `OPENCODE_API_KEY`, everything else works and the
working rule is `non vérifiée`. The bot sends only public Steam data (title,
tags and comments; no author, no Discord message) and never logs the key. It needs **View Channel** and
**Send Messages** in the forum (and read in its threads). Processed post IDs
are kept without time limit in SQLite (`data/discord-modcheck.sqlite3`).
The reply ends by reminding the two Game Master rules (beneficial to RP
without negative impact; coherent with the Exitium Film universe) — see
REFERENTIEL_PROJET.md §2.

Every reply also carries a duplicate-check line, `Pas encore proposé dans ce salon`,
just before that reminder — including posts without a Steam link (name only).
The bot searches the forum's open and archived posts (earlier posts only; the
first message of each is read in sequence and its Steam IDs cached in SQLite,
bounded to 300 s in total) and reports one of three outcomes:

- **already proposed** (`non respectée`) — a certain match: all the Steam links
  of one post are in the other, or the same normalised name (bracket prefixes,
  case, accents and punctuation stripped) when at least one side has no Steam
  link. If the old post's first message is unreadable, its known links are
  incomplete: only the new post's links being all in the old post's known links
  is certain; the reverse inclusion remains unproven;
- **possible duplicate** (`non vérifiée`) — only some Steam links in common
  (for example a shared dependency), the same name with different Steam links,
  or a close name (similarity ≥ 0.85, or one name contained in the other as
  whole words). This is never stated as certain;
- **no earlier post found** (`respectée`) — or `non vérifiée` when some posts
  could not be read, in which case any match found is still shown with the
  incomplete-reading note.

When Steam links match, the reply gives the Workshop IDs in common (3 at most,
followed by (+N) for the remaining IDs).
The matched post's state (`admis`, `refusé`, `marqué X` or `sans marque`) is read
from the bracket prefixes of its title; it does not say whether the post is open
or closed.

Reading first messages needs the **Read Message History** permission in the
forum threads. Limit: a Steam link edited in an old post after its first
message was read is not re-read (the cached IDs are kept).

Dry run (prints only the duplicate line, sends nothing, writes only the
`starters` cache; needs `DISCORD_BOT_TOKEN` and the forum settings above):

```bash
# as the manager account, from the pzmanager directory
bash -c 'source data/scripts/lib/common.sh && source_env --read-only &&
  exec data/scripts/discord/.venv/bin/python data/scripts/discord/modcheck_discord.py "$@"' \
  _ <MOD_ID> ["<post name>"]
```

## Security

- **Two gates, both required**: the bot only obeys commands **in an allowed
  channel** *and* **from a member holding the admin role**. This applies to
  slash commands *and* pasted batches — a non-admin's pasted `pzm …` lines are
  silently ignored (logged, never run or deleted).
- **Every** `pzm` command is reachable, including `admin reset` (world wipe).
  The only protection is the channel + role gate — **keep that role tight**.
- No shell is ever spawned; arguments are passed as an argv list, so text like
  `; rm -rf ~` is handed to `pzm` as literal arguments and rejected.
- `pzm install system` and `pzm install zomboid` need `sudo` and are not offered
  by the bot. `install discord` runs as the manager without sudo;
  installation and service changes are best performed from a terminal.
- Every invocation is logged (who / which channel / which command / exit code)
  in the journal.

## Managing the service

```bash
systemctl --user status pz-discord-bot.service     # state
systemctl --user restart pz-discord-bot.service    # after editing .env
journalctl --user -u pz-discord-bot.service -f      # live logs
```

## Troubleshooting

- **`/pzm` doesn't appear**: refresh Discord (Ctrl+R) or restart the client;
  check the bot is a member of the server (invited with the `bot` scope) and
  can post in the channel.
- **Service keeps restarting**: usually an empty/invalid `DISCORD_BOT_TOKEN`, or
  `PrivilegedIntentsRequired` because the **Message Content** intent is not
  enabled in the Developer Portal (see [Setup](#setup) step 3) — check
  `journalctl --user -u pz-discord-bot.service`.
- **Long output missing / `pzm help` posts nothing**: the bot lacks the *Attach
  Files* permission, so it cannot post the `pzm-output.txt` attachment. It now
  falls back to splitting the output across several code-block messages, but for
  the cleaner single-file behaviour grant *Attach Files* (channel permissions, or
  re-run the invite link with `permissions=44032`).
- **Batch not running / message not deleted**: confirm the bot has the *Manage
  Messages* permission in the channel (re-run the invite link with
  `permissions=44032`); a missing permission is reported in the recap.
- **Commands rejected**: confirm you are in `DISCORD_BOT_CHANNEL_ID` and hold
  `DISCORD_BOT_ADMIN_ROLE_ID`; both are logged on refusal.
- **`python3-venv missing`** at install: `sudo apt install python3-venv` (root).
