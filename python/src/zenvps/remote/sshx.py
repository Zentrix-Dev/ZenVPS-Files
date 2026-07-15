"""SSHX backend: sshx.io terminal-sharing sessions.

SSHX provides a one-line installer at ``https://sshx.io/s/sh`` that creates
a session and prints a URL on stdout.  We exec the installer inside the
container, capture the URL, and surface it to the user.

Requirements:
* The container must have ``curl`` and ``bash`` installed.
* Outbound HTTPS to ``sshx.io`` must be reachable from the container.
"""

from __future__ import annotations

import asyncio
import logging
import re
from typing import Dict, Optional

from ..config import Config
from ..utils.subprocess_async import docker_exec

log = logging.getLogger(__name__)

_SSHX_URL_RE = re.compile(r"https://sshx\.io/s/[A-Za-z0-9]+")
_SSHX_INSTALLER = "curl -sSfL https://sshx.io/install | sh"


class SshxBackend:
    """Provision an sshx.io session inside a VPS container."""

    name = "sshx"

    @staticmethod
    def enabled(cfg: Config) -> bool:
        return cfg.enable_sshx

    @staticmethod
    async def create(container_id: str, vps: Dict, cfg: Config) -> Dict:
        if not SshxBackend.enabled(cfg):
            return {}

        # Ensure curl is present (most base images have it; Debian/Ubuntu don't always)
        await docker_exec(container_id, [
            "bash", "-c", "command -v curl >/dev/null || (apt-get update -qq && apt-get install -y -qq curl 2>&1 | tail -1)"
        ], timeout=120)

        # Install the sshx binary
        install = await docker_exec(container_id, ["bash", "-c", _SSHX_INSTALLER], timeout=120)
        if not install.ok:
            log.warning("sshx install failed for %s: %s", container_id[:12], install.stderr_text())
            return {}

        # Run sshx in non-interactive mode; it prints a URL on the first line.
        # `sshx --no-prefer-demo` selects the closest relay automatically.
        proc = await asyncio.create_subprocess_exec(
            "docker", "exec", container_id, "sshx", "--no-prefer-demo", "--qr=false", "--name", f"vps-{vps.get('vps_id', 'x')}",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=45)
            text = stdout.decode("utf-8", errors="replace")
            m = _SSHX_URL_RE.search(text)
            if not m:
                log.warning("No sshx URL in output for %s: %s", container_id[:12], text[:200])
                return {}
            url = m.group(0)
            log.info("Captured sshx session for %s: %s", container_id[:12], url)
            return {"sshx_session": url}
        except asyncio.TimeoutError:
            log.warning("Timed out waiting for sshx session on %s", container_id[:12])
            try:
                proc.kill()
            except ProcessLookupError:
                pass
            return {}

    @staticmethod
    async def revoke(container_id: str, vps: Dict, cfg: Config) -> None:
        await docker_exec(container_id, ["bash", "-c", "pkill -f sshx 2>/dev/null; true"], timeout=10)

    @staticmethod
    async def status(container_id: str, vps: Dict, cfg: Config) -> str:
        url = vps.get("sshx_session")
        if url:
            return f"Active: <{url}>"
        return "No sshx session provisioned"
