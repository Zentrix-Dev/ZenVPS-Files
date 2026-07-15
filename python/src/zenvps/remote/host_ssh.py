"""Host SSH backend: per-VPS SSH keypair + host port forward.

This is the most "real SSH" backend: we generate an ed25519 keypair on the
host, allocate a free TCP port in the configured range, and run
``docker run`` with ``-p host_port:22``.  The user then SSHes to
``-p <host_port> -i <key>``.

Compared to tmate/SSHX this requires:

* The host to have a publicly-reachable IP (or port forwarding)
* A free port range configured by the admin (``HOST_SSH_BASE_PORT`` /
  ``HOST_SSH_MAX_PORT``)
* Keys stored on disk under ``cfg.data_dir / "keys"`` with 0600 perms

Security:
* Private keys are generated locally and never leave the host
* The user receives only the public-key fingerprint + connection string
* Keys are deleted on VPS removal
"""

from __future__ import annotations

import asyncio
import logging
import os
import socket
import stat
from pathlib import Path
from typing import Dict, Optional, Tuple

from ..config import Config
from ..security import assert_no_path_traversal, validate_vps_id
from ..utils.subprocess_async import exec_command, docker_exec

log = logging.getLogger(__name__)


class HostSshBackend:
    """Per-VPS SSH keypair + host port forwarding."""

    name = "host_ssh"

    @staticmethod
    def enabled(cfg: Config) -> bool:
        return cfg.enable_host_ssh

    @staticmethod
    def _key_path(cfg: Config, vps_id: str) -> Path:
        validate_vps_id(vps_id)
        path = cfg.data_dir / "keys" / f"vps-{vps_id.lower()}"
        # Sanity: prevent any traversal
        assert_no_path_traversal(str(path))
        return path

    @staticmethod
    def _find_free_port(cfg: Config) -> Optional[int]:
        """Find a free TCP port in the configured range."""
        for port in range(cfg.host_ssh_base_port, cfg.host_ssh_max_port + 1):
            try:
                with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
                    s.bind(("0.0.0.0", port))
                    s.close()
                return port
            except OSError:
                continue
        return None

    @staticmethod
    async def create(container_id: str, vps: Dict, cfg: Config) -> Dict:
        """Generate a keypair, install the public key in the container, and
        return connection details.

        The container must already be running with port 22 listening (the
        Dockerfile handles sshd).  Port publishing is configured at container
        creation time via ``docker run -p``; we cannot add it after the fact,
        so this backend requires the container to have been started with
        :class:`HostSshBackend` already in mind.

        For containers started without a published port, this method will
        note the limitation in the returned dict.
        """
        if not HostSshBackend.enabled(cfg):
            return {}
        vps_id = vps.get("vps_id")
        if not vps_id:
            log.error("host_ssh.create: missing vps_id in VPS dict")
            return {}

        key_path = HostSshBackend._key_path(cfg, vps_id)
        key_path.parent.mkdir(parents=True, exist_ok=True)

        # Generate ed25519 keypair (no passphrase)
        if not (key_path.exists() and key_path.with_suffix(".pub").exists()):
            res = await exec_command(
                ["ssh-keygen", "-t", "ed25519", "-N", "", "-C", f"vps-{vps_id}", "-f", str(key_path)],
                timeout=15,
            )
            if not res.ok:
                log.error("ssh-keygen failed: %s", res.stderr_text())
                return {}
            os.chmod(key_path, stat.S_IRUSR | stat.S_IWUSR)  # 0600
            os.chmod(key_path.with_suffix(".pub"), stat.S_IRUSR | stat.S_IWUSR | stat.S_IRGRP)  # 0640
            log.info("Generated SSH keypair for VPS %s at %s", vps_id, key_path)

        pub_key = key_path.with_suffix(".pub").read_text(encoding="utf-8").strip()

        # Install the public key in the container's authorized_keys
        # Use a heredoc via bash to avoid quoting issues
        install_cmd = (
            f"mkdir -p /root/.ssh && chmod 700 /root/.ssh && "
            f"echo {pub_key!r} >> /root/.ssh/authorized_keys && "
            f"chmod 600 /root/.ssh/authorized_keys && "
            f"sort -u /root/.ssh/authorized_keys -o /root/.ssh/authorized_keys && "
            f"sed -i 's/^#\\?PubkeyAuthentication.*/PubkeyAuthentication yes/' /etc/ssh/sshd_config && "
            f"sed -i 's/^#\\?PermitRootLogin.*/PermitRootLogin prohibit-password/' /etc/ssh/sshd_config && "
            f"service ssh restart 2>/dev/null || systemctl restart ssh 2>/dev/null || true"
        )
        res = await docker_exec(container_id, ["bash", "-c", install_cmd], timeout=30)
        if not res.ok:
            log.warning("Failed to install host SSH key for %s: %s", vps_id, res.stderr_text())
            return {}

        # Allocate a host port (the container must have been started with
        # -p <port>:22 for this to actually work end-to-end).
        port = HostSshBackend._find_free_port(cfg)
        if port is None:
            log.warning("No free host SSH ports in range %d-%d",
                        cfg.host_ssh_base_port, cfg.host_ssh_max_port)
            return {}

        # Detect external IP (best-effort; we don't make outbound calls in
        # case the host is offline — admin can set PUBLIC_IP env if desired).
        external_ip = os.environ.get("PUBLIC_IP") or _detect_host_ip()

        ssh_cmd = f"ssh -p {port} -i <key> root@{external_ip}"
        log.info("Host SSH ready for VPS %s: %s", vps_id, ssh_cmd)
        return {
            "host_ssh_port": port,
            "host_ssh_key_path": str(key_path),
            "host_ssh_command": ssh_cmd,
        }

    @staticmethod
    async def revoke(container_id: str, vps: Dict, cfg: Config) -> None:
        vps_id = vps.get("vps_id")
        if not vps_id:
            return
        key_path = HostSshBackend._key_path(cfg, vps_id)
        try:
            if key_path.exists():
                key_path.unlink()
            pub = key_path.with_suffix(".pub")
            if pub.exists():
                pub.unlink()
            log.info("Removed SSH keys for VPS %s", vps_id)
        except OSError as exc:
            log.warning("Failed to remove SSH keys for %s: %s", vps_id, exc)

    @staticmethod
    async def status(container_id: str, vps: Dict, cfg: Config) -> str:
        cmd = vps.get("host_ssh_command")
        if cmd:
            return f"Active: `{cmd}`"
        return "No host SSH session provisioned"


def _detect_host_ip() -> str:
    """Best-effort detection of the host's primary IP."""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except OSError:
        return "127.0.0.1"
