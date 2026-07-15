# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [1.0.0] — 2026-07-13

### Added

- **Complete rewrite** of the VPS Discord bot from the ground up, replacing all prior versions of the original project with a clean, secure, modular codebase.
- **Python implementation** (discord.py 2.x) — mature, readable, easy to deploy.
- **Four remote-access backends**: tmate, SSHX, serveo.net (HTTP+TCP), host SSH with per-VPS keypairs. All four can run concurrently; each can be enabled/disabled via config.
- **JSON database with fcntl locking**: atomic writes via tmp+rename, no race conditions, no external DB dependency.
- **Hardened container isolation**: `--cap-drop=ALL` + curated `--cap-add`, `--memory`/`--cpus`/`--pids-limit`, `--security-opt=no-new-privileges`, randomized per-VPS root password, `PermitRootLogin no`.
- **4-layer anti-abuse**: container-level process scan (3-strike rule), cgroup CPU throttle, host-level `anti-abuse.sh`, optional nftables/iptables egress filter to known mining-pool endpoints.
- **systemd integration**: main service, watchdog timer (60s health probe → restart after 3 failures), logrotate (14-day daily rotation), CLI management tool at `/usr/local/bin/zenvps`.
- **Interactive setup wizard**: guided first-run config for token, owner IDs, brand name.
- **Backup & restore**: gzipped JSON snapshots, automatic pruning to 14 days.
- **Permission system**: OWNER / ADMIN / USER roles with bit-flag checks.
- **Secret scrubbing**: tokens, passwords, and SSH keys are automatically redacted from all log output.
- **Comprehensive documentation**: INSTALL.md, CONFIG.md, SECURITY.md, PERFORMANCE.md, ARCHITECTURE.md, BUGS_FIXED.md.
- **Unit tests** for the security, config, and database modules.

### Security

- Fixed critical token leak from the original project's `.env` file (token must be revoked manually; see SECURITY.md).
- Removed `--privileged --cap-add=ALL` from every container run.
- Removed hardcoded `root:root` SSH password; root login is now disabled by default.
- Removed `subprocess.run(..., shell=True)` everywhere; all subprocess calls use `exec` with arg lists.
- Removed `pickle` for backups; replaced with gzipped JSON.
- Removed hardcoded owner/admin IDs and API keys.
- Added input validation on every value that crosses a trust boundary.
- Added fcntl locking on the database to prevent race conditions.
- Added `PermitRootLogin no` and `passwd -l root` to VPS Dockerfiles.
- Added `--security-opt=no-new-privileges`, `--pids-limit`, `--ulimit` to every `docker run`.
- Added systemd hardening (NoNewPrivileges, ProtectSystem, ProtectKernelTunables, etc.).
- Added log rotation to prevent disk exhaustion.
- Added secret scrubbing in the logger.

### Removed

- The "earn credits by shortening URLs" third-party integration. It was an ad-revenue mechanism for the original author, not a user feature.
- The "renew VPS with credits" feature. Same reason.
- All hardcoded promotional Discord invites and branding from the original project.
- The Flask + Flask-SocketIO web dashboard imports (which were never used).
- The `paramiko`, `pickle`, `base64`, `threading`, `socket`, `shutil` dead imports.
- The unvetted third-party Docker image from the OS selection menu (only official `ubuntu:` and `debian:` images are now allowed).
- The `pkill pytho*` command (would kill unrelated Python processes).
- The `killall apt apt-get dpkg` command (would corrupt the package database).
- The `rm -f /var/lib/dpkg/lock*` command (would corrupt dpkg state).
- The `sed -i "s/TOKEN = ''/TOKEN = '$DISCORD_TOKEN'/"` installer pattern (token in source).

### Fixed

- 65 bugs from the original projects. See [docs/BUGS_FIXED.md](docs/BUGS_FIXED.md) for the complete list.
