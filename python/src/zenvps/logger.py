"""Colored, rotating, multi-channel logging.

* Console output uses ANSI colors when attached to a TTY.
* File handlers rotate daily and keep ``cfg.log_keep_days`` days.
* Sensitive values (tokens, passwords, SSH keys) are scrubbed automatically.
"""

from __future__ import annotations

import logging
import logging.handlers
import re
import sys
from pathlib import Path
from typing import Optional

try:
    from colorama import Fore, Style, init as colorama_init
    colorama_init()
except ImportError:  # pragma: no cover
    class _Dummy:
        def __getattr__(self, _):
            return ""
    Fore = Style = _Dummy()


# ---------------------------------------------------------------------------
# Secret scrubbing
# ---------------------------------------------------------------------------

_TOKEN_RE = re.compile(r"([A-Za-z0-9_\.\-]{50,})")  # Discord-token-like
_PASSWORD_RE = re.compile(r"(password|passwd|pwd|secret|token|key)\s*[:=]\s*(\S+)", re.IGNORECASE)
_SSH_KEY_RE = re.compile(r"-----BEGIN [A-Z ]+PRIVATE KEY-----[\s\S]+?-----END [A-Z ]+PRIVATE KEY-----")


def _scrub(value: str) -> str:
    """Replace anything that looks like a secret with ***REDACTED***."""
    if not isinstance(value, str):
        return value
    value = _SSH_KEY_RE.sub("***REDACTED-KEY***", value)
    value = _PASSWORD_RE.sub(lambda m: f"{m.group(1)}=***REDACTED***", value)
    # Discord tokens — only scrub when long enough to actually be one
    if len(value) >= 50 and value.isprintable():
        value = _TOKEN_RE.sub("***REDACTED-TOKEN***", value)
    return value


class SecretScrubbingFilter(logging.Filter):
    """A logging filter that scrubs secrets from messages and args."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = _scrub(record.msg) if isinstance(record.msg, str) else record.msg
        if record.args:
            if isinstance(record.args, dict):
                record.args = {k: _scrub(v) for k, v in record.args.items()}
            elif isinstance(record.args, tuple):
                record.args = tuple(_scrub(a) if isinstance(a, str) else a for a in record.args)
        return True


# ---------------------------------------------------------------------------
# Color formatter
# ---------------------------------------------------------------------------


class ColoredFormatter(logging.Formatter):
    """ANSI-colored formatter for console output."""

    LEVEL_COLORS = {
        logging.DEBUG: Fore.CYAN,
        logging.INFO: Fore.GREEN,
        logging.WARNING: Fore.YELLOW,
        logging.ERROR: Fore.RED,
        logging.CRITICAL: Fore.RED + Style.BRIGHT,
    }

    def __init__(self, *, use_color: bool = True):
        super().__init__(
            fmt="%(asctime)s │ %(levelname)-7s │ %(name)-24s │ %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )
        self.use_color = use_color

    def format(self, record: logging.LogRecord) -> str:
        base = super().format(record)
        if not self.use_color:
            return base
        color = self.LEVEL_COLORS.get(record.levelno, "")
        if color:
            return f"{color}{base}{Style.RESET_ALL}"
        return base


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def setup_logging(
    *,
    log_dir: Path,
    level: str = "INFO",
    keep_days: int = 14,
    use_color: Optional[bool] = None,
    bot_name: str = "zenvps",
) -> logging.Logger:
    """Configure root logging with console + rotating file handlers.

    Parameters
    ----------
    log_dir:
        Directory for daily log files.  Will be created if missing.
    level:
        Log level name (DEBUG / INFO / WARNING / ERROR / CRITICAL).
    keep_days:
        Number of days to retain log files.
    use_color:
        Force-enable or force-disable ANSI colors.  When ``None`` colors are
        used iff stderr is a TTY.
    bot_name:
        Filename prefix for the log files.
    """
    log_dir.mkdir(parents=True, exist_ok=True)
    if use_color is None:
        use_color = sys.stderr.isatty()

    root = logging.getLogger()
    # Remove existing handlers (idempotent setup)
    for h in list(root.handlers):
        root.removeHandler(h)
    root.setLevel(level)

    scrub = SecretScrubbingFilter()

    # Console
    console = logging.StreamHandler(sys.stderr)
    console.setFormatter(ColoredFormatter(use_color=use_color))
    console.addFilter(scrub)
    root.addHandler(console)

    # All-purpose log (rotates daily)
    main_log = log_dir / f"{bot_name}.log"
    main_handler = logging.handlers.TimedRotatingFileHandler(
        main_log, when="midnight", interval=1, backupCount=keep_days, utc=False
    )
    main_handler.setFormatter(logging.Formatter(
        "%(asctime)s │ %(levelname)-7s │ %(name)-24s │ %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    ))
    main_handler.addFilter(scrub)
    root.addHandler(main_handler)

    # Error-only log
    err_log = log_dir / f"{bot_name}-error.log"
    err_handler = logging.handlers.TimedRotatingFileHandler(
        err_log, when="midnight", interval=1, backupCount=keep_days, utc=False
    )
    err_handler.setLevel(logging.ERROR)
    err_handler.setFormatter(logging.Formatter(
        "%(asctime)s │ %(levelname)-7s │ %(name)-24s │ %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    ))
    err_handler.addFilter(scrub)
    root.addHandler(err_handler)

    # Audit log (only manually emitted audit records)
    audit_log = log_dir / f"{bot_name}-audit.log"
    audit_handler = logging.handlers.TimedRotatingFileHandler(
        audit_log, when="midnight", interval=1, backupCount=keep_days, utc=False
    )
    audit_handler.setFormatter(logging.Formatter(
        "%(asctime)s │ %(message)s", datefmt="%Y-%m-%d %H:%M:%S",
    ))
    audit_logger = logging.getLogger("audit")
    audit_logger.setLevel(logging.INFO)
    audit_logger.propagate = False
    audit_logger.addHandler(audit_handler)

    # Security log
    sec_log = log_dir / f"{bot_name}-security.log"
    sec_handler = logging.handlers.TimedRotatingFileHandler(
        sec_log, when="midnight", interval=1, backupCount=keep_days, utc=False
    )
    sec_handler.setFormatter(logging.Formatter(
        "%(asctime)s │ %(levelname)-7s │ %(message)s", datefmt="%Y-%m-%d %H:%M:%S",
    ))
    sec_logger = logging.getLogger("security")
    sec_logger.setLevel(logging.INFO)
    sec_logger.propagate = False
    sec_logger.addHandler(sec_handler)

    # Install log — only used when running under the installer
    install_log = log_dir / f"{bot_name}-install.log"
    install_handler = logging.handlers.TimedRotatingFileHandler(
        install_log, when="midnight", interval=1, backupCount=30, utc=False
    )
    install_handler.setFormatter(logging.Formatter(
        "%(asctime)s │ %(message)s", datefmt="%Y-%m-%d %H:%M:%S",
    ))
    install_logger = logging.getLogger("install")
    install_logger.setLevel(logging.INFO)
    install_logger.propagate = False
    install_logger.addHandler(install_handler)

    return logging.getLogger(bot_name)


def audit(message: str, **kwargs) -> None:
    """Emit a structured audit record (always written to the audit log)."""
    extra = " ".join(f"{k}={v}" for k, v in sorted(kwargs.items()))
    logging.getLogger("audit").info(f"{message} {extra}".strip())


def security(message: str, *, level: int = logging.INFO, **kwargs) -> None:
    """Emit a structured security record (always written to the security log)."""
    extra = " ".join(f"{k}={v}" for k, v in sorted(kwargs.items()))
    logging.getLogger("security").log(level, f"{message} {extra}".strip())
