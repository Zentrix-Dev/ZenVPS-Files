"""Configuration loading, validation, and default generation.

All runtime configuration is sourced from environment variables (loaded via
.env).  Secrets are never written to source files.  Every value is validated
on startup; invalid values raise :class:`ConfigError` with a human-friendly
message so the installer / CLI can surface the problem cleanly.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import List, Optional

try:
    from dotenv import load_dotenv
except ImportError:  # pragma: no cover - dotenv is in requirements.txt
    load_dotenv = None


class ConfigError(ValueError):
    """Raised when configuration is missing or invalid."""


# ---------------------------------------------------------------------------
# Validation helpers
# ---------------------------------------------------------------------------

_DISCORD_TOKEN_RE = re.compile(r"^[A-Za-z0-9_\.\-]{50,}$")
_USER_ID_RE = re.compile(r"^\d{17,20}$")
_HEX_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
_SAFE_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_\-. ]{0,62}$")


def _parse_id_list(raw: str) -> List[int]:
    """Parse a comma-separated list of Discord user IDs into a list of ints."""
    out: List[int] = []
    for chunk in (raw or "").split(","):
        chunk = chunk.strip()
        if not chunk:
            continue
        if not _USER_ID_RE.match(chunk):
            raise ConfigError(f"Invalid Discord user ID: {chunk!r}")
        out.append(int(chunk))
    return out


def _parse_int(raw: str, *, default: int, minimum: Optional[int] = None,
               maximum: Optional[int] = None) -> int:
    try:
        v = int(raw)
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"Expected integer, got {raw!r}") from exc
    if minimum is not None and v < minimum:
        raise ConfigError(f"Value {v} is below minimum {minimum}")
    if maximum is not None and v > maximum:
        raise ConfigError(f"Value {v} is above maximum {maximum}")
    return v


def _parse_bool(raw: str, *, default: bool = False) -> bool:
    if raw is None or raw == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "y", "on"}


def validate_brand_name(name: str) -> str:
    if not name or not _SAFE_NAME_RE.match(name):
        raise ConfigError(
            f"Invalid brand name {name!r}; must match {_SAFE_NAME_RE.pattern}"
        )
    return name


# ---------------------------------------------------------------------------
# Dataclass
# ---------------------------------------------------------------------------


@dataclass
class Config:
    """Validated runtime configuration.

    All defaults are safe for local development.  Production deployments are
    expected to provide DISCORD_TOKEN, OWNER_IDS, and ADMIN_IDS at minimum.
    """

    # --- Discord -------------------------------------------------------
    discord_token: str = ""
    owner_ids: List[int] = field(default_factory=list)
    admin_ids: List[int] = field(default_factory=list)
    admin_role_ids: List[int] = field(default_factory=list)
    guild_id: Optional[int] = None  # None => global slash commands
    status_text: str = "VPS Manager"

    # --- Branding ------------------------------------------------------
    brand_name: str = "ZenVPS"
    welcome_message: str = "Welcome to your ZenVPS instance."
    embed_color_hex: str = "#5865F2"
    support_discord_invite: str = ""  # e.g. "https://discord.gg/your-code" — shown in /about and /help

    # --- Paths ---------------------------------------------------------
    data_dir: Path = Path("/var/lib/zenvps")
    log_dir: Path = Path("/var/log/zenvps")
    backup_dir: Path = Path("/var/lib/zenvps/backups")
    temp_dir: Path = Path("/var/lib/zenvps/temp")

    # --- Limits --------------------------------------------------------
    max_vps_per_user: int = 2
    max_total_vps: int = 50
    default_memory_mb: int = 1024      # 1 GB
    default_cpu_cores: float = 1.0
    default_disk_mb: int = 10240       # 10 GB
    max_memory_mb: int = 8192
    max_cpu_cores: float = 4.0
    max_disk_mb: int = 51200

    # --- Remote access -------------------------------------------------
    enable_tmate: bool = True
    enable_sshx: bool = True
    enable_serveo: bool = True
    enable_host_ssh: bool = False      # Requires host port allocation
    host_ssh_base_port: int = 22000
    host_ssh_max_port: int = 22999
    sshx_endpoint: str = "sshx.io"

    # --- Container -----------------------------------------------------
    docker_network: str = "bridge"
    container_default_os: str = "ubuntu:22.04"
    container_label: str = "zenvps.managed"
    drop_all_caps: bool = True
    extra_caps: List[str] = field(
        default_factory=lambda: ["CHOWN", "SETUID", "SETGID", "NET_BIND_SERVICE"]
    )

    # --- Anti-abuse ----------------------------------------------------
    enable_anti_abuse: bool = True
    miner_check_interval_sec: int = 300
    miner_strike_limit: int = 3
    cpu_throttle_percent: int = 200   # 2 cores max by default
    egress_filter_enabled: bool = False

    # --- Reliability ---------------------------------------------------
    watchdog_interval_sec: int = 60
    watchdog_failure_threshold: int = 3
    auto_reconnect: bool = True

    # --- Misc ----------------------------------------------------------
    log_level: str = "INFO"
    log_keep_days: int = 14
    enable_setup_wizard: bool = True

    # ------------------------------------------------------------------
    def to_dict(self) -> dict:
        d = asdict(self)
        for k, v in list(d.items()):
            if isinstance(v, Path):
                d[k] = str(v)
        return d

    @property
    def embed_color(self) -> int:
        return int(self.embed_color_hex.lstrip("#"), 16)

    def ensure_directories(self) -> None:
        """Create data/log/backup/temp directories with secure perms."""
        for p in (self.data_dir, self.log_dir, self.backup_dir, self.temp_dir):
            p.mkdir(parents=True, exist_ok=True)
            try:
                os.chmod(p, 0o750)
            except PermissionError:
                # May happen when running without root — fine for dev.
                pass

    def validate(self) -> None:
        """Run all post-load validation.  Raises ConfigError on failure."""
        if not self.discord_token:
            raise ConfigError(
                "DISCORD_TOKEN is not set.  Generate a token at "
                "https://discord.com/developers/applications and put it in "
                "/etc/zenvps.env (or your local .env)."
            )
        if not _DISCORD_TOKEN_RE.match(self.discord_token):
            raise ConfigError(
                "DISCORD_TOKEN does not look like a valid bot token.  "
                "Check that you copied the full token from the developer portal."
            )
        if not self.owner_ids:
            raise ConfigError(
                "OWNER_IDS is empty.  At least one Discord user ID must be "
                "listed as the bot owner to avoid lockout."
            )
        if self.max_vps_per_user < 1:
            raise ConfigError("MAX_VPS_PER_USER must be at least 1")
        if self.max_total_vps < 1:
            raise ConfigError("MAX_TOTAL_VPS must be at least 1")
        if self.default_memory_mb < 256:
            raise ConfigError("DEFAULT_MEMORY_MB must be at least 256")
        if self.default_cpu_cores <= 0:
            raise ConfigError("DEFAULT_CPU_CORES must be > 0")
        if self.host_ssh_base_port >= self.host_ssh_max_port:
            raise ConfigError("HOST_SSH_BASE_PORT must be < HOST_SSH_MAX_PORT")
        validate_brand_name(self.brand_name)
        if not _HEX_COLOR_RE.match(self.embed_color_hex):
            raise ConfigError(
                f"EMBED_COLOR must be #RRGGBB, got {self.embed_color_hex!r}"
            )


# ---------------------------------------------------------------------------
# Loader
# ---------------------------------------------------------------------------

DEFAULTS = Config()


def load_config(env_file: Optional[Path] = None) -> Config:
    """Load configuration from environment (optionally a .env file).

    Parameters
    ----------
    env_file:
        Optional path to a .env file.  When ``None`` and a ``.env`` file is
        present in the current working directory it will be loaded.
    """
    if load_dotenv is not None:
        if env_file is not None:
            load_dotenv(env_file)
        elif Path(".env").exists():
            load_dotenv()

    cfg = Config(
        discord_token=os.getenv("DISCORD_TOKEN", "").strip(),
        owner_ids=_parse_id_list(os.getenv("OWNER_IDS", "")),
        admin_ids=_parse_id_list(os.getenv("ADMIN_IDS", "")),
        admin_role_ids=_parse_id_list(os.getenv("ADMIN_ROLE_IDS", "")),
        guild_id=(int(g) if (g := os.getenv("GUILD_ID", "").strip()) and _USER_ID_RE.match(g) else None),
        status_text=os.getenv("STATUS_TEXT", DEFAULTS.status_text),
        brand_name=validate_brand_name(os.getenv("BRAND_NAME", DEFAULTS.brand_name)),
        welcome_message=os.getenv("WELCOME_MESSAGE", DEFAULTS.welcome_message),
        embed_color_hex=os.getenv("EMBED_COLOR", DEFAULTS.embed_color_hex).lower(),
        support_discord_invite=os.getenv("SUPPORT_DISCORD_INVITE", "").strip(),
        data_dir=Path(os.getenv("DATA_DIR", str(DEFAULTS.data_dir))),
        log_dir=Path(os.getenv("LOG_DIR", str(DEFAULTS.log_dir))),
        backup_dir=Path(os.getenv("BACKUP_DIR", str(DEFAULTS.backup_dir))),
        temp_dir=Path(os.getenv("TEMP_DIR", str(DEFAULTS.temp_dir))),
        max_vps_per_user=_parse_int(os.getenv("MAX_VPS_PER_USER", "2"), default=2, minimum=1),
        max_total_vps=_parse_int(os.getenv("MAX_TOTAL_VPS", "50"), default=50, minimum=1),
        default_memory_mb=_parse_int(os.getenv("DEFAULT_MEMORY_MB", "1024"), default=1024, minimum=256),
        default_cpu_cores=float(os.getenv("DEFAULT_CPU_CORES", "1.0")),
        default_disk_mb=_parse_int(os.getenv("DEFAULT_DISK_MB", "10240"), default=10240, minimum=512),
        max_memory_mb=_parse_int(os.getenv("MAX_MEMORY_MB", "8192"), default=8192, minimum=512),
        max_cpu_cores=float(os.getenv("MAX_CPU_CORES", "4.0")),
        max_disk_mb=_parse_int(os.getenv("MAX_DISK_MB", "51200"), default=51200, minimum=1024),
        enable_tmate=_parse_bool(os.getenv("ENABLE_TMATE", "true"), default=True),
        enable_sshx=_parse_bool(os.getenv("ENABLE_SSHX", "true"), default=True),
        enable_serveo=_parse_bool(os.getenv("ENABLE_SERVEO", "true"), default=True),
        enable_host_ssh=_parse_bool(os.getenv("ENABLE_HOST_SSH", "false"), default=False),
        host_ssh_base_port=_parse_int(os.getenv("HOST_SSH_BASE_PORT", "22000"), default=22000, minimum=1024, maximum=65000),
        host_ssh_max_port=_parse_int(os.getenv("HOST_SSH_MAX_PORT", "22999"), default=22999, minimum=1025, maximum=65535),
        sshx_endpoint=os.getenv("SSHX_ENDPOINT", DEFAULTS.sshx_endpoint),
        docker_network=os.getenv("DOCKER_NETWORK", DEFAULTS.docker_network),
        container_default_os=os.getenv("CONTAINER_DEFAULT_OS", DEFAULTS.container_default_os),
        container_label=os.getenv("CONTAINER_LABEL", DEFAULTS.container_label),
        drop_all_caps=_parse_bool(os.getenv("DROP_ALL_CAPS", "true"), default=True),
        extra_caps=[c.strip().upper() for c in os.getenv("EXTRA_CAPS", "CHOWN,SETUID,SETGID,NET_BIND_SERVICE").split(",") if c.strip()],
        enable_anti_abuse=_parse_bool(os.getenv("ENABLE_ANTI_ABUSE", "true"), default=True),
        miner_check_interval_sec=_parse_int(os.getenv("MINER_CHECK_INTERVAL_SEC", "300"), default=300, minimum=30),
        miner_strike_limit=_parse_int(os.getenv("MINER_STRIKE_LIMIT", "3"), default=3, minimum=1),
        cpu_throttle_percent=_parse_int(os.getenv("CPU_THROTTLE_PERCENT", "200"), default=200, minimum=10, maximum=800),
        egress_filter_enabled=_parse_bool(os.getenv("EGRESS_FILTER_ENABLED", "false"), default=False),
        watchdog_interval_sec=_parse_int(os.getenv("WATCHDOG_INTERVAL_SEC", "60"), default=60, minimum=10),
        watchdog_failure_threshold=_parse_int(os.getenv("WATCHDOG_FAILURE_THRESHOLD", "3"), default=3, minimum=1),
        auto_reconnect=_parse_bool(os.getenv("AUTO_RECONNECT", "true"), default=True),
        log_level=os.getenv("LOG_LEVEL", "INFO").upper(),
        log_keep_days=_parse_int(os.getenv("LOG_KEEP_DAYS", "14"), default=14, minimum=1),
        enable_setup_wizard=_parse_bool(os.getenv("ENABLE_SETUP_WIZARD", "true"), default=True),
    )
    cfg.validate()
    return cfg


def write_example_env(path: Path) -> None:
    """Write a fully-commented .env example file to ``path``."""
    path.write_text(ENV_EXAMPLE, encoding="utf-8")
    try:
        os.chmod(path, 0o600)
    except PermissionError:
        pass


ENV_EXAMPLE = """# ZenVPS bot configuration
# Copy to /etc/zenvps.env or .env and edit values.

# === REQUIRED =========================================================
# Discord bot token from https://discord.com/developers/applications
DISCORD_TOKEN=

# Comma-separated Discord user IDs of the bot owners (full privileges).
# Example: OWNER_IDS=100000000000000001,100000000000000002
OWNER_IDS=

# === Recommended ======================================================
# Comma-separated admin user IDs (can manage all VPS but cannot remove owners).
ADMIN_IDS=
# Comma-separated admin role IDs (per-guild).
ADMIN_ROLE_IDS=
# Restrict slash-command sync to one guild (faster during dev).  Leave blank for global.
GUILD_ID=

# === Branding =========================================================
BRAND_NAME=ZenVPS
WELCOME_MESSAGE=Welcome to your ZenVPS instance.
EMBED_COLOR=#5865F2
STATUS_TEXT=VPS Manager
SUPPORT_DISCORD_INVITE=

# === Paths ============================================================
DATA_DIR=/var/lib/zenvps
LOG_DIR=/var/log/zenvps
BACKUP_DIR=/var/lib/zenvps/backups
TEMP_DIR=/var/lib/zenvps/temp

# === Limits ===========================================================
MAX_VPS_PER_USER=2
MAX_TOTAL_VPS=50
DEFAULT_MEMORY_MB=1024
DEFAULT_CPU_CORES=1.0
DEFAULT_DISK_MB=10240
MAX_MEMORY_MB=8192
MAX_CPU_CORES=4.0
MAX_DISK_MB=51200

# === Remote access ====================================================
ENABLE_TMATE=true
ENABLE_SSHX=true
ENABLE_SERVEO=true
ENABLE_HOST_SSH=false
HOST_SSH_BASE_PORT=22000
HOST_SSH_MAX_PORT=22999
SSHX_ENDPOINT=sshx.io

# === Container isolation ==============================================
DOCKER_NETWORK=bridge
CONTAINER_DEFAULT_OS=ubuntu:22.04
CONTAINER_LABEL=zenvps.managed
DROP_ALL_CAPS=true
EXTRA_CAPS=CHOWN,SETUID,SETGID,NET_BIND_SERVICE

# === Anti-abuse =======================================================
ENABLE_ANTI_ABUSE=true
MINER_CHECK_INTERVAL_SEC=300
MINER_STRIKE_LIMIT=3
CPU_THROTTLE_PERCENT=200
EGRESS_FILTER_ENABLED=false

# === Reliability ======================================================
WATCHDOG_INTERVAL_SEC=60
WATCHDOG_FAILURE_THRESHOLD=3
AUTO_RECONNECT=true

# === Logging ==========================================================
LOG_LEVEL=INFO
LOG_KEEP_DAYS=14
ENABLE_SETUP_WIZARD=true
"""
