"""Async subprocess helpers with timeouts, output limits, and structured logging."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import List, Optional, Sequence

log = logging.getLogger(__name__)


@dataclass
class ExecResult:
    """Result of an :func:`exec_command` call."""
    returncode: int
    stdout: bytes
    stderr: bytes
    timed_out: bool = False

    @property
    def ok(self) -> bool:
        return self.returncode == 0 and not self.timed_out

    def stdout_text(self, *, limit: int = 4096) -> str:
        s = self.stdout.decode("utf-8", errors="replace")
        return s if len(s) <= limit else s[:limit] + f"\n... (truncated, {len(s) - limit} more bytes)"

    def stderr_text(self, *, limit: int = 4096) -> str:
        s = self.stderr.decode("utf-8", errors="replace")
        return s if len(s) <= limit else s[:limit] + f"\n... (truncated, {len(s) - limit} more bytes)"


async def exec_command(
    args: Sequence[str],
    *,
    timeout: float = 60.0,
    input_bytes: Optional[bytes] = None,
    env: Optional[dict] = None,
    cwd: Optional[str] = None,
    max_output: int = 1_048_576,  # 1 MiB per stream
) -> ExecResult:
    """Run ``args`` via :func:`asyncio.create_subprocess_exec` with timeout.

    Notes
    -----
    * Never uses ``shell=True`` — every arg is passed directly.
    * Output streams are capped at ``max_output`` bytes to prevent OOM.
    * On timeout the process is killed and ``timed_out=True`` is returned.
    """
    if not args or not isinstance(args[0], str):
        raise ValueError("args must be a non-empty sequence of strings")

    log.debug("exec: %s", " ".join(args))

    try:
        proc = await asyncio.create_subprocess_exec(
            *args,
            stdin=asyncio.subprocess.PIPE if input_bytes is not None else None,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=env,
            cwd=cwd,
        )
    except FileNotFoundError as exc:
        log.error("Executable not found: %s", args[0])
        return ExecResult(returncode=-1, stdout=b"", stderr=str(exc).encode())
    except PermissionError as exc:
        log.error("Permission denied executing %s: %s", args[0], exc)
        return ExecResult(returncode=-1, stdout=b"", stderr=str(exc).encode())

    async def _read_capped(stream: asyncio.StreamReader) -> bytes:
        return await stream.read(max_output)

    try:
        if input_bytes is not None:
            stdout, stderr = await asyncio.wait_for(
                asyncio.gather(
                    _read_capped(proc.stdout),
                    _read_capped(proc.stderr),
                    proc.communicate(input=input_bytes),
                ),
                timeout=timeout,
            )
            # communicate() returns (stdout, stderr) too; use those
            stdout = stdout if isinstance(stdout, bytes) else b""
            stderr = stderr if isinstance(stderr, bytes) else b""
        else:
            stdout, stderr = await asyncio.wait_for(
                asyncio.gather(_read_capped(proc.stdout), _read_capped(proc.stderr)),
                timeout=timeout,
            )
        returncode = proc.returncode if proc.returncode is not None else -1
        return ExecResult(returncode=returncode, stdout=stdout, stderr=stderr)
    except asyncio.TimeoutError:
        try:
            proc.kill()
        except ProcessLookupError:
            pass
        try:
            await proc.wait()
        except Exception:  # pragma: no cover
            pass
        return ExecResult(returncode=-1, stdout=b"", stderr=b"timeout", timed_out=True)


async def docker_exec(container_id: str, args: Sequence[str], **kwargs) -> ExecResult:
    """Convenience wrapper: run ``docker exec <container> <args>``."""
    if not container_id or not isinstance(container_id, str):
        raise ValueError("container_id is required")
    full_args: List[str] = ["docker", "exec", container_id, *args]
    return await exec_command(full_args, **kwargs)
