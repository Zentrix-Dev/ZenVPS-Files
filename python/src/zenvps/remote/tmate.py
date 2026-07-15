"""tmate backend: in-container SSH session over tmate's relay.

tmate runs entirely inside the VPS container, opens an outbound TLS
connection to tmate's relay, and prints an ``ssh <user>@<host>` line on
stdout.  We capture that line by running ``tmate -F`` (foreground, prints
the session info on stdout and stays attached).
"""

from __future__ import annotations

import asyncio
import logging
import re
from typing import Dict, Optional

from ..config import Config
from ..utils.subprocess_async import docker_exec

log = logging.getLogger(__name__)

_SSH_LINE_RE = re.compile(r"ssh\s+\S+@[\w\.\-]+", re.IGNORECASE)


class TmateBackend:
    """Provision a tmate SSH session inside a VPS container."""

    name = "tmate"

    @staticmethod
    def enabled(cfg: Config) -> bool:
        return cfg.enable_tmate

    @staticmethod
    async def create(container_id: str, vps: Dict, cfg: Config) -> Dict:
        """Start ``tmate -F`` inside the container and capture the SSH line.

        Returns a dict with key ``tmate_session`` to merge into the VPS record.
        """
        if not TmateBackend.enabled(cfg):
            return {}
        # Ensure tmate is installed (best-effort; the image should already
        # have it, but we install on demand to support bare ubuntu/debian).
        ensure = await docker_exec(container_id, [
            "bash", "-c",
            "command -v tmate >/dev/null 2>&1 || (apt-get update -qq && apt-get install -y -qq tmate openssh-client 2>&1 | tail -1)"
        ], timeout=180)
        if not ensure.ok:
            log.warning("tmate install failed for %s: %s", container_id[:12], ensure.stderr_text())

        # Kill any existing tmate session first to avoid duplicate output
        await docker_exec(container_id, ["bash", "-c", "pkill -f 'tmate -F' 2>/dev/null; sleep 1; true"], timeout=10)

        # Spawn tmate -F and read up to ~50 lines looking for the ssh session line
        proc = await asyncio.create_subprocess_exec(
            "docker", "exec", container_id, "tmate", "-F",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            ssh_line: Optional[str] = None
            assert proc.stdout is not None
            for _ in range(80):  # ~80 lines should be enough
                line = await asyncio.wait_for(proc.stdout.readline(), timeout=30)
                if not line:
                    break
                text = line.decode("utf-8", errors="replace").strip()
                # tmate prints lines like:
                #   Connecting to tmate.io...
                #   ssh session:
                #     ssh abc123def@nyc1.tmate.io
                if "ssh session:" in text.lower() or _SSH_LINE_RE.search(text):
                    match = _SSH_LINE_RE.search(text)
                    if match:
                        ssh_line = match.group(0).strip()
                        break
                    # Sometimes the actual ssh line is on the next line
            if not ssh_line:
                log.warning("Failed to capture tmate SSH line for %s", container_id[:12])
                return {}
            log.info("Captured tmate session for %s: %s", container_id[:12], ssh_line)
            return {"tmate_session": ssh_line}
        except asyncio.TimeoutError:
            log.warning("Timed out waiting for tmate session line on %s", container_id[:12])
            return {}
        finally:
            try:
                proc.terminate()
                await asyncio.wait_for(proc.wait(), timeout=5)
            except (ProcessLookupError, asyncio.TimeoutError):
                try:
                    proc.kill()
                except ProcessLookupError:
                    pass

    @staticmethod
    async def revoke(container_id: str, vps: Dict, cfg: Config) -> None:
        """Kill any tmate process inside the container."""
        await docker_exec(container_id, ["bash", "-c", "pkill -f tmate 2>/dev/null; true"], timeout=10)

    @staticmethod
    async def status(container_id: str, vps: Dict, cfg: Config) -> str:
        session = vps.get("tmate_session")
        if session:
            return f"Active: `{session}`"
        return "No tmate session provisioned"
