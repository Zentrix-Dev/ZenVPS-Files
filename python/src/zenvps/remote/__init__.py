"""Remote-access backends.

This package contains four pluggable backends:

* :mod:`tmate`     — in-container tmate SSH session (works behind NAT)
* :mod:`sshx`      — sshx.io terminal-sharing session (HTTPS-based)
* :mod:`serveo`    — serveo.net HTTP/TCP port forwarding
* :mod:`host_ssh`  — host-port SSH with per-VPS keypairs

Each backend exposes the same minimal interface:

* ``async def create(container_id: str, vps: dict, cfg: Config) -> dict``
    Provision a new session and return updated fields to merge into the VPS
    record (e.g. ``{"tmate_session": "ssh ..."}``).

* ``async def revoke(container_id: str, vps: dict, cfg: Config) -> None``
    Tear down any state created by :func:`create`.

* ``async def status(container_id: str, vps: dict, cfg: Config) -> str``
    Return a short human-readable status string for embeds.
"""

from .tmate import TmateBackend
from .sshx import SshxBackend
from .serveo import ServeoBackend
from .host_ssh import HostSshBackend

__all__ = ["TmateBackend", "SshxBackend", "ServeoBackend", "HostSshBackend"]
