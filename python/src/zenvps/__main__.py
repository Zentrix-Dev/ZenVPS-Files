"""Entry point for ``python -m zenvps``.

Loads config, sets up logging, and starts the bot.  Handles Ctrl-C / SIGTERM
cleanly.
"""

from __future__ import annotations

import asyncio
import logging
import os
import signal
import sys
from pathlib import Path

from .bot import VPSBot
from .config import ConfigError, load_config
from .logger import setup_logging

log = logging.getLogger("zenvps")


def _resolve_env_file() -> Path | None:
    """Find the .env file to load.

    Priority:
    1. ``$ZENVPS_ENV`` (explicit override)
    2. ``/etc/zenvps.env`` (system-wide, installed by the installer)
    3. ``./.env`` (local dev)
    """
    if explicit := os.environ.get("ZENVPS_ENV"):
        p = Path(explicit)
        if p.exists():
            return p
    p = Path("/etc/zenvps.env")
    if p.exists():
        return p
    p = Path(".env")
    if p.exists():
        return p
    return None


async def _main() -> int:
    env_file = _resolve_env_file()
    try:
        cfg = load_config(env_file)
    except ConfigError as exc:
        # No logging yet — print to stderr
        print(f"❌ Configuration error: {exc}", file=sys.stderr)
        print("   See /etc/zenvps.env (or .env) and the docs/CONFIG.md file.", file=sys.stderr)
        return 2

    setup_logging(
        log_dir=cfg.log_dir,
        level=cfg.log_level,
        keep_days=cfg.log_keep_days,
        bot_name="zenvps",
    )
    log.info("Starting %s bot (brand=%s)", "ZenVPS", cfg.brand_name)
    log.info("Data dir: %s", cfg.data_dir)
    log.info("Log dir:  %s", cfg.log_dir)
    cfg.ensure_directories()

    bot = VPSBot(cfg)

    # Graceful shutdown on SIGINT / SIGTERM
    loop = asyncio.get_running_loop()
    stop_event = asyncio.Event()

    def _signal_handler():
        log.info("Received shutdown signal")
        stop_event.set()

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, _signal_handler)
        except NotImplementedError:
            # Windows doesn't support add_signal_handler; fall back to default
            signal.signal(sig, lambda *_: _signal_handler())

    bot_task = asyncio.create_task(bot.start(cfg.discord_token))
    stop_task = asyncio.create_task(stop_event.wait())

    await asyncio.wait({bot_task, stop_task}, return_when=asyncio.FIRST_COMPLETED)

    if not bot_task.done():
        await bot.close()
        try:
            await asyncio.wait_for(bot_task, timeout=10)
        except asyncio.TimeoutError:
            bot_task.cancel()

    log.info("Bot has shut down")
    return 0


def main() -> None:
    try:
        rc = asyncio.run(_main())
    except KeyboardInterrupt:
        rc = 0
    sys.exit(rc)


if __name__ == "__main__":
    main()
