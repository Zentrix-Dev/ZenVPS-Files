"""serveo.net backend: HTTP and TCP forwarding via SSH reverse tunnels.

Serveo is a free service that exposes local ports to the internet via SSH
reverse port forwarding.  We use it for two slash commands:

* ``/port-http <container> <port>`` — forward HTTP/HTTPS to a serveo URL
* ``/port-add <container> <port>``  — forward a raw TCP port

The SSH command runs inside the VPS container, so the user's service must
already be listening on ``localhost:<port>`` inside the container.
"""

from __future__ import annotations

import asyncio
import logging
import random
import re
from typing import Dict, Optional, Tuple

from ..config import Config
from ..security import validate_port
from ..utils.subprocess_async import docker_exec

log = logging.getLogger(__name__)

_SERVEO_HOST = "serveo.net"
_HTTP_URL_RE = re.compile(r"https?://[\w\.\-]+\.serveo\.net", re.IGNORECASE)


def _random_tcp_port() -> int:
    """Random port for serveo TCP forwarding (30000-40000 avoid conflicts)."""
    return random.SystemRandom().randint(30000, 40000)


class ServeoBackend:
    """Provision serveo.net HTTP or TCP forwarding."""

    name = "serveo"

    @staticmethod
    def enabled(cfg: Config) -> bool:
        return cfg.enable_serveo

    @staticmethod
    async def create_http(container_id: str, vps: Dict, cfg: Config, container_port: int) -> Tuple[bool, str]:
        """Forward HTTP/HTTPS to ``container_port``.

        Returns ``(success, url_or_message)``.
        """
        if not ServeoBackend.enabled(cfg):
            return False, "Serveo backend is disabled"
        validate_port(container_port)

        # Ensure openssh-client is present
        await docker_exec(container_id, [
            "bash", "-c", "command -v ssh >/dev/null || (apt-get update -qq && apt-get install -y -qq openssh-client 2>&1 | tail -1)"
        ], timeout=120)

        # Run ssh in foreground; serveo prints the URL on stdout
        proc = await asyncio.create_subprocess_exec(
            "docker", "exec", container_id,
            "ssh", "-o", "StrictHostKeyChecking=no", "-o", "UserKnownHostsFile=/dev/null",
            "-o", "ExitOnForwardFailure=yes", "-R",
            f"80:localhost:{container_port}", _SERVEO_HOST,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=30)
            text = (stdout + stderr).decode("utf-8", errors="replace")
            m = _HTTP_URL_RE.search(text)
            if m:
                url = m.group(0)
                log.info("serveo HTTP forwarding for %s: %s", container_id[:12], url)
                return True, url
            return False, f"No URL captured from serveo: {text[:200]}"
        except asyncio.TimeoutError:
            try:
                proc.kill()
            except ProcessLookupError:
                pass
            return False, "Timed out waiting for serveo"

    @staticmethod
    async def create_tcp(container_id: str, vps: Dict, cfg: Config, container_port: int) -> Tuple[bool, int, str]:
        """Forward a raw TCP port.

        Returns ``(success, public_port, message)``.
        """
        if not ServeoBackend.enabled(cfg):
            return False, 0, "Serveo backend is disabled"
        validate_port(container_port)
        public_port = _random_tcp_port()

        await docker_exec(container_id, [
            "bash", "-c", "command -v ssh >/dev/null || (apt-get update -qq && apt-get install -y -qq openssh-client 2>&1 | tail -1)"
        ], timeout=120)

        # Start ssh in background inside the container; -f makes it fork after auth.
        res = await docker_exec(container_id, [
            "bash", "-c",
            f"ssh -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null "
            f"-o ExitOnForwardFailure=yes -R {public_port}:localhost:{container_port} "
            f"{_SERVEO_HOST} -N -f"
        ], timeout=30)
        if not res.ok:
            return False, 0, f"ssh failed: {res.stderr_text()[:200]}"
        log.info("serveo TCP forwarding for %s: public_port=%d -> container:%d",
                 container_id[:12], public_port, container_port)
        return True, public_port, ""

    @staticmethod
    async def create(container_id: str, vps: Dict, cfg: Config) -> Dict:
        """Default backend entry point — does nothing for serveo.

        Serveo is invoked per-port via :meth:`create_http` / :meth:`create_tcp`
        rather than once per VPS.
        """
        return {}

    @staticmethod
    async def revoke(container_id: str, vps: Dict, cfg: Config) -> None:
        """Kill all serveo SSH tunnels in the container."""
        await docker_exec(container_id, [
            "bash", "-c", "pkill -f 'ssh.*serveo.net' 2>/dev/null; true"
        ], timeout=10)

    @staticmethod
    async def status(container_id: str, vps: Dict, cfg: Config) -> str:
        url = vps.get("serveo_url")
        if url:
            return f"Active: <{url}>"
        return "No serveo forwarding provisioned"
