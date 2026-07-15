"""Backup & restore: JSON snapshot to disk.

The original VPSbot used Python ``pickle`` for backups, which is unsafe —
a tampered backup file can execute arbitrary code on restore.  We use
plain JSON instead.  Backups are written atomically and compressed with
gzip to save space.
"""

from __future__ import annotations

import gzip
import json
import logging
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from .database import Database

log = logging.getLogger(__name__)


def backup(db: Database, backup_dir: Path, *, keep: int = 14) -> Path:
    """Write a timestamped gzipped JSON snapshot of the database.

    Returns the path to the new backup file.  Old backups beyond ``keep``
    are pruned.
    """
    backup_dir.mkdir(parents=True, exist_ok=True)
    snapshot = db.snapshot()
    ts = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    path = backup_dir / f"zenvps-backup-{ts}.json.gz"

    # Atomic write via tmp + rename
    fd, tmp = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(backup_dir))
    try:
        with os.fdopen(fd, "wb") as fh:
            with gzip.GzipFile(fileobj=fh, mode="wb", mtime=0) as gz:
                gz.write(json.dumps(snapshot, indent=2, sort_keys=True).encode("utf-8"))
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    finally:
        with contextlib_suppress():
            if os.path.exists(tmp):
                os.remove(tmp)

    # Prune old backups
    backups = sorted(backup_dir.glob("zenvps-backup-*.json.gz"),
                     key=lambda p: p.name, reverse=True)
    for old in backups[keep:]:
        try:
            old.unlink()
            log.debug("Pruned old backup %s", old.name)
        except OSError as exc:
            log.warning("Failed to prune %s: %s", old, exc)

    log.info("Backup written to %s (%d bytes)", path, path.stat().st_size)
    return path


def restore(db: Database, backup_path: Path) -> None:
    """Restore a gzipped JSON snapshot.  Raises on malformed input."""
    if not backup_path.exists():
        raise FileNotFoundError(f"Backup file not found: {backup_path}")

    # Strict JSON decoding — never use pickle, never eval()
    with backup_path.open("rb") as fh:
        with gzip.GzipFile(fileobj=fh, mode="rb") as gz:
            try:
                snapshot = json.loads(gz.read().decode("utf-8"))
            except (json.JSONDecodeError, UnicodeDecodeError) as exc:
                raise ValueError(f"Backup file is corrupt: {exc}") from exc

    if not isinstance(snapshot, dict) or "schema_version" not in snapshot:
        raise ValueError("Backup file does not look like a zenvps snapshot")
    if snapshot.get("schema_version") != 1:
        raise ValueError(
            f"Unsupported backup schema version: {snapshot.get('schema_version')}"
        )

    db.restore(snapshot)
    log.info("Restored database from %s", backup_path)


def list_backups(backup_dir: Path) -> list[Path]:
    """List backup files, newest first."""
    if not backup_dir.exists():
        return []
    return sorted(backup_dir.glob("zenvps-backup-*.json.gz"),
                  key=lambda p: p.name, reverse=True)


class contextlib_suppress:
    """Tiny stand-in for contextlib.suppress to avoid an import for one use."""

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return True
