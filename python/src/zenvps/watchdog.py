"""Health-check watchdog.

Periodically verifies that the bot can reach Discord and Docker.  After
``cfg.watchdog_failure_threshold`` consecutive failures the watchdog writes
a ``watchdog.fail`` marker file and exits the process — systemd's
``Restart=on-failure`` then brings us back automatically.

The marker file is consumed by the CLI management tool to surface
"bot is restarting" status without having to query the systemd journal.
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
from pathlib import Path
from typing import Optional

from .config import Config

log = logging.getLogger(__name__)


class Watchdog:
    """Background health monitor."""

    def __init__(self, cfg: Config, bot, docker_mgr, *, on_failure: Optional[callable] = None):
        self.cfg = cfg
        self.bot = bot
        self.docker = docker_mgr
        self.on_failure = on_failure
        self._task: Optional[asyncio.Task] = None
        self._failures = 0
        self._marker: Path = cfg.data_dir / "watchdog.fail"

    async def start(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._loop())
            log.info("Watchdog started (interval=%ds, threshold=%d)",
                     self.cfg.watchdog_interval_sec, self.cfg.watchdog_failure_threshold)

    async def stop(self) -> None:
        if self._task and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None

    async def _loop(self) -> None:
        await asyncio.sleep(10)
        while True:
            try:
                ok = await self._check_once()
                if ok:
                    if self._failures > 0:
                        log.info("Watchdog recovered after %d failures", self._failures)
                    self._failures = 0
                    self._clear_marker()
                else:
                    self._failures += 1
                    log.warning("Watchdog check failed (%d/%d)",
                                self._failures, self.cfg.watchdog_failure_threshold)
                    if self._failures >= self.cfg.watchdog_failure_threshold:
                        await self._trigger_failure()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # pragma: no cover
                log.exception("Watchdog loop crashed: %s", exc)
            await asyncio.sleep(self.cfg.watchdog_interval_sec)

    async def _check_once(self) -> bool:
        # 1. Discord reachable (bot.latency < 30s)
        if self.bot.is_closed():
            return False
        if self.bot.latency > 30.0:
            return False
        # 2. Docker reachable
        if not await self.docker.ping():
            return False
        return True

    async def _trigger_failure(self) -> None:
        log.critical("Watchdog threshold reached — triggering restart")
        try:
            self._marker.write_text(
                f"failed at {time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}\n",
                encoding="utf-8",
            )
        except OSError:
            pass
        if self.on_failure:
            try:
                await self.on_failure()
            except Exception:  # pragma: no cover
                pass
        # Force exit; systemd will restart us
        os._exit(2)

    def _clear_marker(self) -> None:
        try:
            if self._marker.exists():
                self._marker.unlink()
        except OSError:
            pass
