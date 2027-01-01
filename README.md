# PZManager

[![License: CC BY-NC-SA 4.0](https://img.shields.io/badge/License-CC%20BY--NC--SA%204.0-lightgrey.svg)](https://creativecommons.org/licenses/by-nc-sa/4.0/)
[![Platform](https://img.shields.io/badge/platform-Debian%2012%20%7C%20Ubuntu%2022.04%2B-blue.svg)](https://www.debian.org/)
[![Build 42](https://img.shields.io/badge/Project%20Zomboid-Build%2042-green.svg)](https://projectzomboid.com/)

**Zero-config** Project Zomboid **Build 42** dedicated server manager. Install in one command, everything works out of the box.

## Features

- **Simple CLI** - `pzm server start`, `pzm server stop`, `pzm backup create`...
- **Auto-updates** - Detects mod and server updates every 5 min, triggers maintenance automatically
- **Auto-backups** - Hourly incremental snapshots with [GFS retention](docs/CONFIGURATION.md#backups) + off-site ZIPs
- **Local map recovery** - Restore constructions in a rectangle from a snapshot, with preview and automatic rollback on failure (`pzm backup restore-zone`)
- **Auto-maintenance** - Daily system/server updates at 4:30 AM
- **Adaptive memory restart** - Requests a restart at 18 GiB resident service RAM or near-full heap; heap capped at 16 GiB within a 20 GiB service budget
- **Discord notifications** - Server status, mod updates, maintenance alerts, periodic health monitoring
- **Discord command bot** - Run `pzm` from Discord (`/pzm …`)
- **Player warnings** - In-game countdown messages before restarts
- **SteamID whitelist** - B42 access control (`Open=false`); auto-removes access of long-inactive players (keeps their character)

## Installation

**Requirements**: Debian 12 / Ubuntu 22.04+, 4GB+ RAM, root access,
[SteamCMD APT components enabled](docs/QUICKSTART.md#prerequisites)

```bash
curl -fsSL https://raw.githubusercontent.com/Rhadamanthe0/pzmanager/main/data/scripts/install.sh | sudo bash
```

Custom username (for multiple servers on the same machine):
```bash
curl -fsSL https://raw.githubusercontent.com/Rhadamanthe0/pzmanager/main/data/scripts/install.sh | sudo PZ_USER=pzuser42 bash
```

That's it. Server ready in ~10 minutes.

## Usage

Basic commands: see [QUICKSTART.md — Basic Commands](docs/QUICKSTART.md#basic-commands).

## Discord Setup (Optional)

```bash
nano ~/pzmanager/.env
# Add: DISCORD_WEBHOOK="https://discord.com/api/webhooks/..."
```

Want to run `pzm` **from** Discord (`/pzm server …`, `/pzm rcon …`)? Set up the
command bot: [docs/DISCORD_BOT.md](docs/DISCORD_BOT.md).

## Documentation

Full index, including which document owns which topic:
**[docs/README.md](docs/README.md)**.

## License

CC BY-NC-SA 4.0 - Free for personal use. Commercial use requires permission.

Le plafond partagé PZ (jeu et gestion), sa migration et ses limites sont décrits
dans [ADVANCED.md](docs/ADVANCED.md#budget-memoire-partage-de-pz).
