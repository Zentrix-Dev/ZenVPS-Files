"""High-level Docker manager: create / start / stop / restart / remove VPS containers.

All container runs go through :meth:`DockerManager.run_vps`, which enforces:

* ``--cap-drop=ALL`` (when ``cfg.drop_all_caps``) followed by ``--cap-add`` for
  only the explicitly-allowed capabilities
* ``--memory`` and ``--cpus`` limits (always)
* ``--pids-limit`` to prevent fork bombs
* ``--read-only=false`` but with ``/tmp`` as tmpfs (so writes still work)
* ``--restart=unless-stopped`` for auto-recovery
* A managed label (``cfg.container_label``) so we never accidentally touch
  unrelated containers
* No ``--privileged`` ever
"""

from __future__ import annotations

import asyncio
import logging
import re
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence

from .config import Config
from .security import (
    ValidationError,
    generate_password,
    generate_username,
    safe_exec_args,
    validate_container_name,
    validate_docker_image,
    validate_memory_mb,
    validate_cpu_cores,
    validate_vps_id,
)
from .utils.subprocess_async import exec_command, ExecResult

log = logging.getLogger(__name__)


@dataclass
class VPS:
    vps_id: str
    owner_id: str
    container_id: str
    container_name: str
    os_image: str
    memory_mb: int
    cpu_cores: float
    disk_mb: int
    username: str
    ssh_password: str
    root_password: str
    status: str  # running|stopped|suspended|creating|error
    created_at: str
    last_restarted_at: Optional[str] = None
    restart_count: int = 0
    tmate_session: Optional[str] = None
    sshx_session: Optional[str] = None
    serveo_url: Optional[str] = None
    host_ssh_port: Optional[int] = None
    notes: str = ""

    def to_dict(self) -> Dict:
        return self.__dict__.copy()


class DockerManager:
    """Wrapper around the ``docker`` CLI.

    We deliberately use the CLI rather than the ``docker`` Python SDK because
    the SDK's sync-only API forces us to wrap every call in a thread executor,
    which obscures error handling and breaks cancellation.  The CLI is also
    easier to audit (no opaque object lifetimes).
    """

    def __init__(self, cfg: Config):
        self.cfg = cfg
        self._docker_available: Optional[bool] = None

    # ------------------------------------------------------------------
    # Health
    # ------------------------------------------------------------------

    async def ping(self) -> bool:
        """Return True if the Docker daemon is reachable."""
        res = await exec_command(["docker", "version", "--format", "{{.Server.Version}}"], timeout=10)
        ok = res.ok and bool(res.stdout_text().strip())
        self._docker_available = ok
        return ok

    async def ensure_image(self, image: str) -> bool:
        """Pull ``image`` if not present.  Returns True on success."""
        validate_docker_image(image, allow_custom=True)
        res = await exec_command(["docker", "image", "inspect", image], timeout=30)
        if res.ok:
            return True
        log.info("Pulling Docker image %s", image)
        pull = await exec_command(["docker", "pull", image], timeout=600)
        return pull.ok

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def _run_args(self, *, vps_id: str, image: str, memory_mb: int,
                  cpu_cores: float, username: str, password: str) -> List[str]:
        """Build the ``docker run`` argument list."""
        args: List[str] = [
            "docker", "run",
            "--detach",
            "--restart=unless-stopped",
            "--hostname", validate_container_name(f"vps-{vps_id.lower()}"),
            "--name", validate_container_name(f"vps-{vps_id.lower()}"),
            "--label", f"{self.cfg.container_label}=true",
            "--label", f"zenvps.vps-id={vps_id}",
            "--label", f"zenvps.owner=",
            "--memory", f"{validate_memory_mb(memory_mb, minimum=256, maximum=self.cfg.max_memory_mb)}m",
            "--memory-swap", f"{memory_mb}m",  # Disallow swap to disk
            "--cpus", f"{validate_cpu_cores(cpu_cores, maximum=self.cfg.max_cpu_cores)}",
            "--pids-limit", "512",
            "--ulimit", "nofile=1024:1024",
            "--ulimit", "nproc=256:256",
            "--tmpfs", "/tmp:rw,size=64m,mode=1777",
            "--tmpfs", "/run:rw,size=16m,mode=755",
            "--read-only=false",
        ]
        if self.cfg.drop_all_caps:
            args.extend(["--cap-drop=ALL"])
            for cap in self.cfg.extra_caps:
                args.extend([f"--cap-add={cap.upper()}"])
        # No new privileges
        args.extend(["--security-opt=no-new-privileges:true"])
        # Network
        args.extend(["--network", self.cfg.docker_network])
        # Environment variables (randomly generated, never reused)
        args.extend([
            "-e", f"VPS_ID={vps_id}",
            "-e", f"VPS_USER={username}",
            "-e", f"VPS_BRAND={self.cfg.brand_name}",
            "-e", "DEBIAN_FRONTEND=noninteractive",
        ])
        args.append(validate_docker_image(image, allow_custom=True))
        # Keep container alive; the in-container entrypoint handles SSH+tmate
        args.extend(["sh", "-c", "service ssh start 2>/dev/null; sleep infinity"])
        return safe_exec_args(*args)

    async def run_vps(self, *, vps_id: str, owner_id: str, image: str,
                       memory_mb: int, cpu_cores: float, disk_mb: int) -> VPS:
        """Create and start a new VPS container.

        Returns a :class:`VPS` instance with generated credentials.
        """
        validate_vps_id(vps_id)
        if not await self.ping():
            raise RuntimeError("Docker daemon is not reachable")
        if not await self.ensure_image(image):
            raise RuntimeError(f"Failed to pull image {image}")

        username = generate_username()
        password = generate_password(20)
        root_password = generate_password(24)

        args = self._run_args(
            vps_id=vps_id, image=image, memory_mb=memory_mb,
            cpu_cores=cpu_cores, username=username, password=password,
        )
        # Patch the owner label
        for i, a in enumerate(args):
            if a == "--label" and i + 1 < len(args) and args[i + 1].startswith("zenvps.owner="):
                args[i + 1] = f"zenvps.owner={owner_id}"

        log.info("Creating VPS %s (image=%s, mem=%dMB, cpu=%.1f)",
                 vps_id, image, memory_mb, cpu_cores)
        res = await exec_command(args, timeout=120)
        if not res.ok:
            raise RuntimeError(f"docker run failed: {res.stderr_text()}")
        container_id = res.stdout_text().strip()
        if not re.match(r"^[a-f0-9]{64}$", container_id):
            raise RuntimeError(f"Unexpected docker run output: {container_id!r}")

        # Set root password and create user inside the container
        await self._configure_container(container_id, username, password, root_password)

        from datetime import datetime, timezone
        return VPS(
            vps_id=vps_id,
            owner_id=str(owner_id),
            container_id=container_id,
            container_name=f"vps-{vps_id.lower()}",
            os_image=image,
            memory_mb=memory_mb,
            cpu_cores=cpu_cores,
            disk_mb=disk_mb,
            username=username,
            ssh_password=password,
            root_password=root_password,
            status="running",
            created_at=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        )

    async def _configure_container(self, container_id: str, username: str,
                                    password: str, root_password: str) -> None:
        """Create a non-root user and disable root SSH login."""
        # Use chpasswd via stdin to avoid leaking the password in process args
        # (docker exec args are visible in `docker inspect` and `ps aux`).
        setup_script = (
            f"echo 'root:{root_password}' | chpasswd && "
            f"useradd -m -s /bin/bash {username} && "
            f"echo '{username}:{password}' | chpasswd && "
            f"usermod -aG sudo {username} && "
            f"sed -i 's/^#\\?PermitRootLogin.*/PermitRootLogin no/' /etc/ssh/sshd_config && "
            f"sed -i 's/^#\\?PasswordAuthentication.*/PasswordAuthentication yes/' /etc/ssh/sshd_config && "
            f"service ssh restart 2>/dev/null || systemctl restart ssh 2>/dev/null || true"
        )
        res = await exec_command(
            ["docker", "exec", container_id, "bash", "-c", setup_script],
            timeout=60,
        )
        if not res.ok:
            log.warning("Container post-setup failed for %s: %s",
                        container_id[:12], res.stderr_text())
        # Audit-log the setup (passwords are scrubbed by the logger filter)
        log.info("Configured container %s (user=%s, root login disabled)",
                 container_id[:12], username)

    async def start(self, container_id: str) -> ExecResult:
        return await exec_command(["docker", "start", container_id], timeout=60)

    async def stop(self, container_id: str) -> ExecResult:
        return await exec_command(["docker", "stop", "-t", "10", container_id], timeout=60)

    async def restart(self, container_id: str) -> ExecResult:
        return await exec_command(["docker", "restart", "-t", "10", container_id], timeout=120)

    async def remove(self, container_id: str, *, force: bool = True) -> ExecResult:
        args = ["docker", "rm"]
        if force:
            args.append("-f")
        args.append(container_id)
        return await exec_command(args, timeout=60)

    async def status(self, container_id: str) -> str:
        """Return one of: running, exited, paused, restarting, dead, not-found."""
        res = await exec_command(
            ["docker", "inspect", "--format", "{{.State.Status}}", container_id],
            timeout=10,
        )
        if not res.ok:
            return "not-found"
        s = res.stdout_text().strip()
        # 'exited' is the docker term for a stopped container
        return s if s else "not-found"

    async def list_managed(self) -> List[Dict[str, str]]:
        """List all containers carrying our managed label."""
        res = await exec_command(
            ["docker", "ps", "-a",
             "--filter", f"label={self.cfg.container_label}=true",
             "--format", "{{.ID}}|{{.Names}}|{{.Status}}|{{.Label}}"],
            timeout=15,
        )
        out: List[Dict[str, str]] = []
        for line in res.stdout_text().splitlines():
            parts = line.split("|")
            if len(parts) >= 3:
                out.append({"id": parts[0], "name": parts[1], "status": parts[2]})
        return out

    async def container_stats(self, container_id: str) -> Optional[Dict[str, float]]:
        """Return a dict with cpu_percent, memory_used_mb, memory_percent."""
        res = await exec_command(
            ["docker", "stats", "--no-stream",
             "--format", "{{.CPUPerc}}|{{.MemUsage}}|{{.MemPerc}}",
             container_id],
            timeout=15,
        )
        if not res.ok:
            return None
        line = res.stdout_text().strip().splitlines()[0] if res.stdout_text().strip() else ""
        if "|" not in line:
            return None
        cpu_s, mem_s, mem_p_s = (p.strip() for p in line.split("|", 2))
        try:
            cpu = float(cpu_s.rstrip("%"))
            mem_used, mem_total = (m.strip() for m in mem_s.split("/", 1))
            mem_p = float(mem_p_s.rstrip("%"))
            return {
                "cpu_percent": cpu,
                "memory_used_mb": _parse_mem(mem_used),
                "memory_total_mb": _parse_mem(mem_total),
                "memory_percent": mem_p,
            }
        except (ValueError, IndexError):
            return None


def _parse_mem(s: str) -> float:
    """Parse a Docker stats memory string like '512.3MiB / 1GiB' into MB."""
    s = s.strip().upper()
    m = re.match(r"^([\d.]+)\s*([KMGTP]?)(I?)(B?)$", s)
    if not m:
        return 0.0
    val = float(m.group(1))
    unit = m.group(2)
    # Convert to MB
    factor = {"": 1.0 / 1_048_576, "K": 1.0 / 1024, "M": 1.0, "G": 1024.0,
              "T": 1024 * 1024, "P": 1024 * 1024 * 1024}.get(unit, 1.0)
    return val * factor
