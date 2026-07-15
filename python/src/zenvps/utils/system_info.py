"""System information collection (CPU, RAM, disk, network, Docker)."""

from __future__ import annotations

import asyncio
import logging
import os
import platform
import re
import shutil
import socket
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Optional

log = logging.getLogger(__name__)


@dataclass
class SystemStats:
    cpu_percent: float = 0.0
    cpu_cores: int = 0
    memory_total_mb: int = 0
    memory_used_mb: int = 0
    memory_percent: float = 0.0
    swap_total_mb: int = 0
    swap_used_mb: int = 0
    disk_total_gb: float = 0.0
    disk_used_gb: float = 0.0
    disk_percent: float = 0.0
    load_1: float = 0.0
    load_5: float = 0.0
    load_15: float = 0.0
    uptime_seconds: int = 0
    kernel: str = ""
    hostname: str = ""
    boot_time: float = 0.0
    net_bytes_sent: int = 0
    net_bytes_recv: int = 0
    docker_running: bool = False
    docker_containers: int = 0
    docker_images: int = 0
    last_updated: float = field(default_factory=time.time)

    def to_dict(self) -> Dict:
        return self.__dict__.copy()


def _read_proc_meminfo() -> Dict[str, int]:
    out: Dict[str, int] = {}
    try:
        with open("/proc/meminfo", "r") as fh:
            for line in fh:
                m = re.match(r"^(\w+):\s+(\d+)", line)
                if m:
                    out[m.group(1)] = int(m.group(2))
    except OSError:
        pass
    return out


def _read_proc_loadavg() -> tuple:
    try:
        with open("/proc/loadavg", "r") as fh:
            parts = fh.read().split()
            return float(parts[0]), float(parts[1]), float(parts[2])
    except OSError:
        return 0.0, 0.0, 0.0


def _read_uptime() -> int:
    try:
        with open("/proc/uptime", "r") as fh:
            return int(float(fh.read().split()[0]))
    except OSError:
        return 0


def _read_net_dev() -> tuple:
    """Return (bytes_sent, bytes_recv) summed across all interfaces."""
    sent = recv = 0
    try:
        with open("/proc/net/dev", "r") as fh:
            for line in fh.readlines()[2:]:
                if ":" not in line:
                    continue
                iface, rest = line.split(":", 1)
                parts = rest.split()
                if len(parts) >= 9:
                    recv += int(parts[0])
                    sent += int(parts[8])
    except OSError:
        pass
    return sent, recv


def _cpu_percent() -> float:
    """Compute CPU percent by sampling /proc/stat over a short window."""
    def _sample() -> tuple:
        try:
            with open("/proc/stat", "r") as fh:
                line = fh.readline()
                parts = line.split()[1:]
                vals = [int(x) for x in parts[:4]]
                # user, nice, system, idle
                return sum(vals), vals[3]
        except OSError:
            return 0, 0
    t1_total, t1_idle = _sample()
    time.sleep(0.1)
    t2_total, t2_idle = _sample()
    dt = t2_total - t1_total
    di = t2_idle - t1_idle
    if dt <= 0:
        return 0.0
    return max(0.0, min(100.0, (1.0 - di / dt) * 100.0))


def collect_sync() -> SystemStats:
    """Synchronous system info collection (blocking; ~100ms for CPU sample)."""
    mem = _read_proc_meminfo()
    mem_total_kb = mem.get("MemTotal", 0)
    mem_avail_kb = mem.get("MemAvailable", mem.get("MemFree", 0))
    mem_used_kb = mem_total_kb - mem_avail_kb
    swap_total_kb = mem.get("SwapTotal", 0)
    swap_free_kb = mem.get("SwapFree", 0)
    swap_used_kb = swap_total_kb - swap_free_kb

    du = shutil.disk_usage("/")
    load1, load5, load15 = _read_proc_loadavg()
    sent, recv = _read_net_dev()

    return SystemStats(
        cpu_percent=_cpu_percent(),
        cpu_cores=os.cpu_count() or 0,
        memory_total_mb=mem_total_kb // 1024,
        memory_used_mb=max(0, mem_used_kb) // 1024,
        memory_percent=(mem_used_kb / mem_total_kb * 100) if mem_total_kb else 0.0,
        swap_total_mb=swap_total_kb // 1024,
        swap_used_mb=max(0, swap_used_kb) // 1024,
        disk_total_gb=du.total / (1024 ** 3),
        disk_used_gb=du.used / (1024 ** 3),
        disk_percent=du.used / du.total * 100 if du.total else 0.0,
        load_1=load1, load_5=load5, load_15=load15,
        uptime_seconds=_read_uptime(),
        kernel=platform.release(),
        hostname=socket.gethostname(),
        boot_time=time.time() - _read_uptime(),
        net_bytes_sent=sent,
        net_bytes_recv=recv,
        docker_running=_docker_running(),
        docker_containers=_docker_container_count(),
        docker_images=_docker_image_count(),
        last_updated=time.time(),
    )


async def collect() -> SystemStats:
    """Async wrapper: run blocking collection in a thread executor."""
    return await asyncio.to_thread(collect_sync)


# ---------------------------------------------------------------------------
# Docker helpers (sync; cheap shell-outs)
# ---------------------------------------------------------------------------


def _docker_running() -> bool:
    return shutil.which("docker") is not None and Path("/var/run/docker.sock").exists()


def _docker_container_count() -> int:
    try:
        import subprocess
        out = subprocess.run(
            ["docker", "ps", "-aq", "--filter", "label=zenvps.managed"],
            capture_output=True, text=True, timeout=5, check=False,
        )
        return len([l for l in out.stdout.splitlines() if l.strip()])
    except Exception:
        return 0


def _docker_image_count() -> int:
    try:
        import subprocess
        out = subprocess.run(
            ["docker", "images", "-aq"],
            capture_output=True, text=True, timeout=5, check=False,
        )
        return len([l for l in out.stdout.splitlines() if l.strip()])
    except Exception:
        return 0


def format_uptime(seconds: int) -> str:
    """Human-readable uptime like '3d 4h 12m'."""
    if seconds < 60:
        return f"{seconds}s"
    minutes, sec = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    days, hours = divmod(hours, 24)
    parts = []
    if days:
        parts.append(f"{days}d")
    if hours:
        parts.append(f"{hours}h")
    if minutes and not days:
        parts.append(f"{minutes}m")
    return " ".join(parts) or "<1m"


def format_bytes(num: int) -> str:
    """Format a byte count with IEC units."""
    for unit in ("B", "KB", "MB", "GB", "TB", "PB"):
        if abs(num) < 1024.0:
            return f"{num:.1f} {unit}"
        num /= 1024.0
    return f"{num:.1f} EB"
