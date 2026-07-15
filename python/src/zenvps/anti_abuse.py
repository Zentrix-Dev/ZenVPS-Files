"""Anti-abuse: in-container miner detection + cgroup CPU throttling.

Three layers of defense:

1. **Process scan** — every ``cfg.miner_check_interval_sec`` seconds, run
   ``ps aux`` inside each running VPS container and match the output
   against a curated miner-name regex.  Word-boundary matching avoids
   false positives like "swimming**pool**" matching "**pool**".

2. **Strike counter** — three strikes (configurable) suspends the VPS
   and DMs the owner.  Strikes reset after 24h of clean operation.

3. **cgroup throttle** — when ``cfg.cpu_throttle_percent`` is set, we
   apply ``docker update --cpus`` to the container so a runaway VPS
   can't starve its neighbours even before the miner check fires.

The optional external ``anti-abuse.sh`` script (shipped in ``scripts/``)
can be enabled as a separate systemd service for host-level CPU killing.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from typing import Dict, List, Optional

from .config import Config
from .database import Database
from .utils.subprocess_async import docker_exec, exec_command

log = logging.getLogger(__name__)
security_log = logging.getLogger("security")

# Curated miner / abuse process patterns.  Word-boundary matched.
# This list is intentionally conservative — false positives are worse
# than false negatives here (we suspend legit users).
MINER_PATTERNS: List[re.Pattern] = [
    re.compile(r"\bxmrig\b", re.IGNORECASE),
    re.compile(r"\bethminer\b", re.IGNORECASE),
    re.compile(r"\bcgminer\b", re.IGNORECASE),
    re.compile(r"\bsgminer\b", re.IGNORECASE),
    re.compile(r"\bbfgminer\b", re.IGNORECASE),
    re.compile(r"\bminerd\b", re.IGNORECASE),
    re.compile(r"\bcpuminer\b", re.IGNORECASE),
    re.compile(r"\bclaymore\b", re.IGNORECASE),
    re.compile(r"\bnbminer\b", re.IGNORECASE),
    re.compile(r"\bt-rex\b", re.IGNORECASE),
    re.compile(r"\bphoenixminer\b", re.IGNORECASE),
    re.compile(r"\bteamredminer\b", re.IGNORECASE),
    re.compile(r"\bnicehash\b", re.IGNORECASE),
    re.compile(r"\bstratum\+tcp://", re.IGNORECASE),
    re.compile(r"\bcryptonight\b", re.IGNORECASE),
]

# Stress / fork-bomb patterns
ABUSE_PATTERNS: List[re.Pattern] = [
    re.compile(r"\bstress-ng\b", re.IGNORECASE),
    re.compile(r"\bstress\b", re.IGNORECASE),
    re.compile(r"\bforkbomb\b", re.IGNORECASE),
    re.compile(r"\bhping3?\b", re.IGNORECASE),
    re.compile(r"\b:(){:|:&};:", re.IGNORECASE),  # classic fork bomb
]


class AntiAbuseMonitor:
    """Background task that scans all running VPS for mining / abuse."""

    def __init__(self, cfg: Config, db: Database, docker_mgr, bot=None):
        self.cfg = cfg
        self.db = db
        self.docker = docker_mgr
        self.bot = bot  # discord.Bot; used to DM owners.  Optional.
        self._task: Optional[asyncio.Task] = None

    async def start(self) -> None:
        if not self.cfg.enable_anti_abuse:
            log.info("Anti-abuse monitor is disabled by config")
            return
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._loop())
            log.info("Anti-abuse monitor started (interval=%ds, strike_limit=%d)",
                     self.cfg.miner_check_interval_sec, self.cfg.miner_strike_limit)

    async def stop(self) -> None:
        if self._task and not self._task.done():
            self._task.cancel()
            try:
                await self._task
            except asyncio.CancelledError:
                pass
            self._task = None

    async def _loop(self) -> None:
        await asyncio.sleep(5)  # initial delay to let containers settle
        while True:
            try:
                await self._scan_once()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # pragma: no cover
                log.exception("Anti-abuse scan crashed: %s", exc)
            await asyncio.sleep(self.cfg.miner_check_interval_sec)

    async def _scan_once(self) -> None:
        vps_list = self.db.list_all_vps()
        for vps in vps_list:
            if vps.get("status") != "running":
                continue
            cid = vps.get("container_id")
            if not cid:
                continue
            try:
                await self._scan_container(vps)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.warning("Scan failed for VPS %s: %s", vps.get("vps_id"), exc)

    async def _scan_container(self, vps: Dict) -> None:
        cid = vps["container_id"]
        # Cheap container status check first
        status = await self.docker.status(cid)
        if status != "running":
            return

        # ps with full args; cap output at 256 KB to avoid DoS
        res = await docker_exec(cid, ["ps", "aux"], timeout=15)
        if not res.ok:
            return
        output = res.stdout_text(limit=262144).lower()

        hits: List[str] = []
        for pat in MINER_PATTERNS + ABUSE_PATTERNS:
            m = pat.search(output)
            if m:
                hits.append(m.group(0))

        if not hits:
            # Clean — decay strikes by 1 (down to 0)
            current = vps.get("miner_strikes", 0)
            if current > 0 and time.time() - _parse_ts(vps.get("last_restarted_at")) > 86400:
                self.db.update_vps(vps["vps_id"], {"miner_strikes": max(0, current - 1)})
            return

        # Miner detected
        strikes = self.db.increment_miner_strike(vps["vps_id"])
        security_log.warning(
            "Miner detected vps=%s owner=%s hits=%s strikes=%d/%d",
            vps["vps_id"], vps.get("owner_id"), ",".join(hits),
            strikes, self.cfg.miner_strike_limit,
        )
        await self._notify_owner(
            vps,
            f"⚠️ Suspicious process detected on your VPS `{vps['vps_id']}`: `{', '.join(hits)}`.  "
            f"Strike {strikes}/{self.cfg.miner_strike_limit}.  The VPS will be suspended if more are detected."
        )

        if strikes >= self.cfg.miner_strike_limit:
            await self._suspend(vps, hits)

    async def _suspend(self, vps: Dict, hits: List[str]) -> None:
        cid = vps["container_id"]
        log.warning("Suspending VPS %s for abuse: %s", vps["vps_id"], ",".join(hits))
        await self.docker.stop(cid)
        self.db.update_vps(vps["vps_id"], {"status": "suspended", "miner_strikes": 0})
        security_log.error(
            "VPS suspended vps=%s owner=%s reason=miner hits=%s",
            vps["vps_id"], vps.get("owner_id"), ",".join(hits),
        )
        await self._notify_owner(
            vps,
            f"🚫 Your VPS `{vps['vps_id']}` has been **suspended** for abuse policy violation "
            f"(detected: `{', '.join(hits)}`).  Contact an admin to appeal."
        )

    async def _notify_owner(self, vps: Dict, message: str) -> None:
        if not self.bot:
            return
        try:
            owner_id = int(vps.get("owner_id", 0))
            if not owner_id:
                return
            user = await self.bot.fetch_user(owner_id)
            await user.send(message)
        except Exception as exc:  # pragma: no cover
            log.debug("Could not DM owner of %s: %s", vps.get("vps_id"), exc)

    async def apply_cpu_throttle(self, container_id: str, cpu_percent: int) -> bool:
        """Apply ``docker update --cpus`` to enforce a CPU limit.

        ``cpu_percent`` is a percentage (100 = 1 full core).  This is
        idempotent and safe to call repeatedly.
        """
        cores = max(0.1, cpu_percent / 100.0)
        res = await exec_command(
            ["docker", "update", "--cpus", f"{cores:.2f}", container_id],
            timeout=15,
        )
        if res.ok:
            log.debug("Throttled %s to %.2f CPUs", container_id[:12], cores)
        else:
            log.warning("Failed to throttle %s: %s", container_id[:12], res.stderr_text())
        return res.ok


def _parse_ts(s: Optional[str]) -> float:
    """Parse an ISO-8601 timestamp; returns 0 on failure."""
    if not s:
        return 0.0
    try:
        from datetime import datetime
        return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()
    except (ValueError, TypeError):
        return 0.0
