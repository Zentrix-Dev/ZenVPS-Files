# ZenVPS Files

> **Made by [ZentrixDev](https://github.com/ZentrixDev)**

This package contains the bot source code for ZenVPS — a hardened, modular Python Discord bot for managing Docker-based VPS containers. It does **not** contain the installer — that's in the companion `ZenVPS-Installer-v1.0.0.zip` package.

## What's inside

```
ZenVPS-Files/
├── README.md                 ← this file
├── LICENSE                   ← MIT
├── CHANGELOG.md              ← version history
└── python/                   ← Python implementation
    ├── .env.example          ← fully-commented example config
    ├── pyproject.toml        ← PEP 621 metadata + setuptools config
    ├── requirements.txt      ← pinned pip dependencies
    ├── src/zenvps/           ← source code
    │   ├── __init__.py
    │   ├── __main__.py       ← entry point: `python -m zenvps`
    │   ├── bot.py            ← Bot class — wires everything together
    │   ├── config.py         ← Config dataclass + validation
    │   ├── database.py       ← JSON-on-disk with fcntl locking
    │   ├── docker_mgr.py     ← Docker lifecycle (drop-caps, limits)
    │   ├── security.py       ← input validators + secret generators
    │   ├── permissions.py    ← RBAC (OWNER / ADMIN / USER)
    │   ├── anti_abuse.py     ← container-level miner scanner
    │   ├── watchdog.py       ← health probe (restart on 3 failures)
    │   ├── backup.py         ← gzipped JSON snapshots
    │   ├── logger.py         ← colored + rotating + secret-scrubbed
    │   ├── remote/           ← remote-access backends
    │   │   ├── tmate.py      ← in-container SSH over tmate.io
    │   │   ├── sshx.py       ← sshx.io terminal sharing
    │   │   ├── serveo.py     ← serveo.net HTTP + TCP forwarding
    │   │   └── host_ssh.py   ← per-VPS SSH keypair + host port
    │   ├── cogs/             ← Discord slash commands
    │   │   ├── user_cmds.py  ← /deploy, /list, /vps …
    │   │   ├── admin_cmds.py ← /admin …
    │   │   ├── remote_cmds.py← /ssh …
    │   │   └── meta_cmds.py  ← /ping, /help, /health, /version, /about
    │   ├── ui/               ← embeds, views, modals
    │   │   ├── embeds.py
    │   │   ├── views.py
    │   │   └── modals.py
    │   └── utils/
    │       ├── subprocess_async.py  ← async exec with timeouts + caps
    │       ├── system_info.py       ← CPU/RAM/disk/Docker stats
    │       └── validators.py        ← re-exports from security.py
    └── tests/                ← pytest unit tests
        ├── test_config.py
        ├── test_database.py
        └── test_security.py
```

## Quick start

The easiest path: just run the installer. It `git clone`s this package from GitHub for you automatically.

```bash
# 1. Extract just the installer
unzip ZenVPS-Installer-v1.0.0.zip

# 2. Run it — it will git-clone this package from GitHub
sudo bash ZenVPS-Installer/install.sh install

# 3. The wizard will prompt for your Discord bot token + owner ID + Discord server invite
```

See the installer's [`README.md`](../ZenVPS-Installer/README.md) for full installation instructions.

### Offline / local install

If you can't `git clone` from GitHub (e.g. offline machine, firewall), extract this ZIP next to the installer and pick "Use a local copy" when prompted:

```bash
unzip ZenVPS-Installer-v1.0.0.zip
unzip ZenVPS-Files-v1.0.0.zip
sudo bash ZenVPS-Installer/install.sh install
# → choose option 2 when asked where to get the source from
```

### For development

If you want to run the bot directly from a git checkout (no installer):

```bash
cd python

# Create a venv and install deps
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt

# Create a .env (or set the env vars directly)
cp .env.example .env
# Edit .env and fill in DISCORD_TOKEN + OWNER_IDS

# Run the bot
PYTHONPATH=src .venv/bin/python -m zenvps
```

## Running the tests

```bash
cd python
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt pytest
PYTHONPATH=src .venv/bin/python -m pytest tests/ -v
```

All 48 tests should pass:

```
tests/test_config.py ......
tests/test_database.py ..........
tests/test_security.py ............................
48 passed in 0.08s
```

## Configuration

All configuration is read from environment variables. A fully-commented example is in [`python/.env.example`](python/.env.example).

### Minimum required

```ini
DISCORD_TOKEN=<your bot token from https://discord.com/developers/applications>
OWNER_IDS=<your Discord user ID>
```

### Recommended

```ini
ADMIN_IDS=<comma-separated admin user IDs>
ADMIN_ROLE_IDS=<comma-separated admin role IDs>
GUILD_ID=<your test server ID for instant slash-command sync>
SUPPORT_DISCORD_INVITE=<your Discord server invite link, shown in /about and /help>
```

### Common overrides

```ini
BRAND_NAME=MyCoolVPS
MAX_VPS_PER_USER=3
DEFAULT_MEMORY_MB=2048
ENABLE_HOST_SSH=true
LOG_LEVEL=DEBUG
```

See the installer's [`docs/CONFIG.md`](../ZenVPS-Installer/docs/CONFIG.md) for the full reference.

## Architecture overview

```
┌──────────────────────┐
│   Discord WebSocket  │
└──────────┬───────────┘
           │ slash commands
┌──────────┴───────────┐
│      ZenVPS Bot      │
│  ┌────────────────┐  │
│  │  Permission    │  │
│  │  Checker (RBAC)│  │
│  └───────┬────────┘  │
│          │            │
│  ┌───────┴────────┐   │
│  │     Cogs       │   │
│  └───────┬────────┘   │
└──────────┼────────────┘
   ┌───────┴────────┐
   │   Database     │   JSON + fcntl lock
   │ (zenvps.json)  │   atomic tmp+rename
   └────────────────┘
   ┌────────────────┐
   │  DockerManager │   docker CLI via async subprocess
   └───────┬────────┘
           │
   ┌───────┴────────┐
   │ Docker daemon  │
   │  /var/run/     │
   │  docker.sock   │
   └───────┬────────┘
           │
   ┌───────┴────────┐
   │  VPS containers│
   │  (Ubuntu/Debian)│
   └────────────────┘
```

For the full architecture walkthrough, see [`docs/ARCHITECTURE.md`](../ZenVPS-Installer/docs/ARCHITECTURE.md) in the installer package.

## Slash command reference

### User commands

| Command | Description |
|---|---|
| `/deploy [os_image] [memory_mb] [cpu_cores] [disk_mb]` | Create a new VPS |
| `/list` | List your VPS instances |
| `/vps info <vps_id>` | Show VPS details |
| `/vps start <vps_id>` | Start a stopped VPS |
| `/vps stop <vps_id>` | Stop a running VPS |
| `/vps restart <vps_id>` | Restart a VPS |
| `/vps delete <vps_id>` | Permanently delete a VPS |
| `/vps regen-ssh <vps_id>` | Regenerate SSH session |
| `/vps stats <vps_id>` | Live CPU/RAM |
| `/vps shell <vps_id>` | Show all shell options |
| `/vps transfer <vps_id>` | Transfer ownership (modal) |

### Remote-access commands

| Command | Description |
|---|---|
| `/ssh tmate <vps_id>` | Provision or show tmate session |
| `/ssh sshx <vps_id>` | Provision or show sshx.io session |
| `/ssh serveo-http <vps_id> <port>` | Forward HTTP via serveo.net |
| `/ssh serveo-tcp <vps_id> <port>` | Forward a TCP port via serveo.net |
| `/ssh host <vps_id>` | Provision or show host SSH |
| `/ssh revoke <vps_id>` | Revoke all remote sessions for a VPS |

### Admin commands

| Command | Description |
|---|---|
| `/admin stats` | Node-wide system statistics |
| `/admin vps-list` | List all VPS (paginated) |
| `/admin suspend <vps_id>` | Suspend a VPS |
| `/admin unsuspend <vps_id>` | Unsuspend a VPS |
| `/admin delete <vps_id>` | Force-delete any VPS |
| `/admin edit <vps_id> [memory_mb] [cpu_cores]` | Edit VPS resource limits |
| `/admin ban <user>` | Ban a user (modal for reason) |
| `/admin unban <user>` | Unban a user |
| `/admin list-banned` | List banned users |
| `/admin backup` | Create a database backup |
| `/admin list-backups` | List available backups |
| `/admin add-admin <user>` | Add an admin (owner only) |
| `/admin remove-admin <user>` | Remove an admin (owner only) |
| `/admin list-admins` | List all admins + owners |
| `/admin reset` | ⚠️ Delete ALL VPS and reset DB (owner only, double-confirm) |

### Meta commands

| Command | Description |
|---|---|
| `/ping` | Bot latency (color-coded) |
| `/help` | Show available commands (role-aware, shows support Discord invite if set) |
| `/health` | Health summary (Discord, Docker, disk, memory, load, VPS count) |
| `/version` | Bot, Python, discord.py versions |
| `/about` | About this bot (shows author + support Discord invite if set) |

## Security model

- **No `--privileged`** — every VPS container runs with `--cap-drop=ALL` + curated `--cap-add`
- **No `shell=True`** — all subprocess calls use `create_subprocess_exec` with arg lists
- **No pickle** — backups are gzipped JSON, restored via `json.loads()`
- **No hardcoded credentials** — tokens/IDs read from env vars only
- **Secret scrubbing** — the logger auto-redacts Discord tokens, passwords, and SSH keys
- **Input validation** — every value crossing a trust boundary passes through `security.py`
- **Permission checks** — bit-flag RBAC (`PermissionChecker.can(user, Permission.CREATE_VPS)`)
- **Container hardening** — `--memory`, `--cpus`, `--pids-limit=512`, `--security-opt=no-new-privileges`

For the full security writeup, see [`docs/SECURITY.md`](../ZenVPS-Installer/docs/SECURITY.md) in the installer package.

## Anti-abuse (4 layers)

1. **Container-level process scan** — every 5 minutes, run `ps aux` inside each VPS; match against curated miner regex (word boundaries); 3 strikes → suspend
2. **cgroup CPU throttle** — every container gets `--cpus` from `CPU_THROTTLE_PERCENT`
3. **Host-level `anti-abuse.sh`** — separate systemd service that scans host processes with `pgrep`
4. **Network egress filter** — optional nftables/iptables rules blocking 50+ known mining pool domains

## Database schema

Single JSON document, atomic writes via `tmp + os.replace`, protected by `fcntl.flock`:

```json
{
  "schema_version": 1,
  "vps": {
    "ABC12345": {
      "vps_id": "ABC12345",
      "owner_id": "100000000000000001",
      "container_id": "abc123def...",
      "container_name": "vps-abc12345",
      "os_image": "ubuntu:22.04",
      "memory_mb": 1024,
      "cpu_cores": 1.0,
      "disk_mb": 10240,
      "username": "u3kf82",
      "ssh_password": "***",
      "root_password": "***",
      "tmate_session": "ssh abc@nyc1.tmate.io",
      "sshx_session": "https://sshx.io/s/abc123",
      "serveo_url": null,
      "host_ssh_command": null,
      "status": "running",
      "created_at": "2026-07-13T10:00:00Z",
      "last_restarted_at": null,
      "restart_count": 0,
      "miner_strikes": 0
    }
  },
  "users": {
    "100000000000000001": {
      "user_id": "100000000000000001",
      "username": "alice",
      "banned": false,
      "first_seen": "2026-07-13T10:00:00Z",
      "vps_count_lifetime": 1
    }
  },
  "admins": ["100000000000000002"],
  "settings": {},
  "stats": { "total_vps_created": 1, "total_restarts": 0 }
}
```

## Extension points

### Adding a new remote-access backend

1. Create `python/src/zenvps/remote/<name>.py` with `create`, `revoke`, `status` methods
2. Add `enable_<name>: bool = False` to `Config` and `ENABLE_<NAME>=false` to `.env.example`
3. Wire it into `/deploy` and `/vps delete` in `cogs/user_cmds.py`
4. Add a `/ssh <name> <vps_id>` subcommand in `cogs/remote_cmds.py`

### Adding a new slash command

1. Add the command to the appropriate cog (`user_cmds`, `admin_cmds`, etc.)
2. Use `permissions.is_admin(interaction)` / `permissions.is_owner(interaction.user.id)` checks
3. Use `ui/embeds.py` builders for the response
4. If the command takes user input, validate it via `security.py`

## Critical security notice

The original archives uploaded for this rebuild contained real Discord bot tokens in their `.env` files. **Those tokens must be revoked immediately** at <https://discord.com/developers/applications> → Bot → Reset Token.

This rebuild never stores tokens in source code. The `.env.example` file ships with `DISCORD_TOKEN=` empty.

## License

MIT. See [`LICENSE`](LICENSE).

---

## Credits

**Made by [ZentrixDev](https://github.com/ZentrixDev)**

This project is a clean-room rewrite of several prior Discord VPS bot projects, addressing critical security vulnerabilities (leaked tokens, `--privileged` containers, hardcoded `root:root` SSH passwords, `pickle`-based backups, `shell=True` subprocess calls) and code-quality issues (65 bugs catalogued in the installer's `docs/BUGS_FIXED.md`). No code from the original projects is reproduced in this codebase — every file is original work.

If you find this project useful, please ⭐ star the repository on GitHub. Bug reports and pull requests are welcome.
