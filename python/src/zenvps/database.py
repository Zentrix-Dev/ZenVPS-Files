"""JSON-on-disk database with fcntl locking.

The original project used a flat ``database.txt`` with no locking and was
subject to lost writes under concurrency.  This module replaces it with a
single JSON document protected by an exclusive ``fcntl`` lock, written
atomically via ``tmp + rename``.  No external dependencies; ``json`` and
``fcntl`` are both stdlib.

Schema (v1)::

    {
      "schema_version": 1,
      "vps": {
        "<vps_id>": {
          "vps_id": "...",
          "owner_id": "100000000000000001",
          "container_id": "...",
          "container_name": "...",
          "os_image": "ubuntu:22.04",
          "memory_mb": 1024,
          "cpu_cores": 1.0,
          "disk_mb": 10240,
          "username": "ubuntu",
          "ssh_password": "***",            # plaintext, stored in 0600-perm JSON file
          "root_password": "***",           # plaintext, stored in 0600-perm JSON file
          "tmate_session": "ssh ...",
          "sshx_session": "https://sshx.io/...",
          "serveo_url": "https://...",
          "host_ssh_port": 22001,
          "host_ssh_key_path": "/var/lib/zenvps/keys/vps-XYZ",
          "status": "running",  # running|stopped|suspended|creating|error
          "created_at": "2026-07-13T10:00:00Z",
          "last_restarted_at": null,
          "restart_count": 0,
          "miner_strikes": 0,
          "notes": ""
        }
      },
      "users": {
        "<user_id>": {
          "user_id": "...",
          "username": "...",
          "banned": false,
          "ban_reason": "",
          "vps_count_lifetime": 0,
          "first_seen": "..."
        }
      },
      "admins": ["<user_id>", ...],
      "settings": { "max_total_vps": 50, ... },
      "stats": { "total_vps_created": 0, "total_restarts": 0 }
    }
"""

from __future__ import annotations

import contextlib
import fcntl
import json
import os
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

SCHEMA_VERSION = 1


def _utcnow_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _empty_db() -> Dict[str, Any]:
    return {
        "schema_version": SCHEMA_VERSION,
        "vps": {},
        "users": {},
        "admins": [],
        "settings": {},
        "stats": {"total_vps_created": 0, "total_restarts": 0},
    }


# ---------------------------------------------------------------------------
# Locking
# ---------------------------------------------------------------------------


@contextlib.contextmanager
def _file_lock(lock_path: Path):
    """Blocking exclusive flock on ``lock_path``.

    A separate ``.lock`` file is used so that the atomic rename of the main
    JSON file does not race with readers holding the lock.
    """
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    fh = open(lock_path, "a+")
    try:
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
        yield
    finally:
        fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
        fh.close()


# ---------------------------------------------------------------------------
# Database
# ---------------------------------------------------------------------------


class Database:
    """Thread-safe JSON database.

    All public methods are safe to call concurrently from any thread.  Each
    call acquires an exclusive flock for the duration of the read+write so
    that no two writers can interleave.  Reads also acquire the lock to
    avoid observing a half-written file.
    """

    def __init__(self, path: Path):
        self.path = Path(path)
        self.lock_path = self.path.with_suffix(self.path.suffix + ".lock")
        self._local = threading.local()
        if not self.path.exists():
            self._write_raw(_empty_db())

    # ------------------------------------------------------------------
    # Low-level IO
    # ------------------------------------------------------------------

    def _read_raw(self) -> Dict[str, Any]:
        for attempt in range(5):
            try:
                with self.path.open("r", encoding="utf-8") as fh:
                    return json.load(fh)
            except (json.JSONDecodeError, FileNotFoundError):
                # Atomic rename may have been mid-flight; back off briefly.
                time.sleep(0.05 * (attempt + 1))
        raise RuntimeError(f"Database file {self.path} is unreadable after 5 attempts")

    def _write_raw(self, data: Dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # tmp + rename for atomicity; file is on the same filesystem so
        # os.replace is atomic on POSIX.
        fd, tmp_path = tempfile.mkstemp(
            prefix=self.path.name + ".", suffix=".tmp", dir=str(self.path.parent)
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(data, fh, indent=2, sort_keys=True)
                fh.write("\n")
                fh.flush()
                os.fsync(fh.fileno())
            os.chmod(tmp_path, 0o600)
            os.replace(tmp_path, self.path)
        finally:
            with contextlib.suppress(FileNotFoundError):
                if os.path.exists(tmp_path):
                    os.remove(tmp_path)

    @contextlib.contextmanager
    def _transaction(self):
        """Acquire the flock, yield a mutable dict, commit on success."""
        with _file_lock(self.lock_path):
            data = self._read_raw()
            yield data
            self._write_raw(data)

    # ------------------------------------------------------------------
    # VPS operations
    # ------------------------------------------------------------------

    def upsert_vps(self, vps: Dict[str, Any]) -> None:
        vid = vps.get("vps_id")
        if not vid:
            raise ValueError("vps_id is required")
        with self._transaction() as data:
            existing = data["vps"].get(vid, {})
            existing.update(vps)
            data["vps"][vid] = existing
            # Bump lifetime stat only when newly created
            if vps.get("created_at") and not existing.get("_counted"):
                data["stats"]["total_vps_created"] = (
                    data["stats"].get("total_vps_created", 0) + 1
                )
                existing["_counted"] = True

    def remove_vps(self, vps_id: str) -> bool:
        with self._transaction() as data:
            if vps_id not in data["vps"]:
                return False
            del data["vps"][vps_id]
            return True

    def get_vps(self, vps_id: str) -> Optional[Dict[str, Any]]:
        with self._transaction() as data:
            v = data["vps"].get(vps_id)
            return dict(v) if v else None

    def get_vps_by_container(self, container_id: str) -> Optional[Dict[str, Any]]:
        with self._transaction() as data:
            for v in data["vps"].values():
                if v.get("container_id") == container_id:
                    return dict(v)
        return None

    def list_user_vps(self, user_id: int | str) -> List[Dict[str, Any]]:
        uid = str(user_id)
        with self._transaction() as data:
            return [dict(v) for v in data["vps"].values() if v.get("owner_id") == uid]

    def list_all_vps(self) -> List[Dict[str, Any]]:
        with self._transaction() as data:
            return [dict(v) for v in data["vps"].values()]

    def count_user_vps(self, user_id: int | str) -> int:
        return len(self.list_user_vps(user_id))

    def count_total_vps(self) -> int:
        with self._transaction() as data:
            return len(data["vps"])

    def update_vps(self, vps_id: str, updates: Dict[str, Any]) -> bool:
        with self._transaction() as data:
            if vps_id not in data["vps"]:
                return False
            data["vps"][vps_id].update(updates)
            return True

    def increment_restart(self, vps_id: str) -> None:
        with self._transaction() as data:
            v = data["vps"].get(vps_id)
            if not v:
                return
            v["restart_count"] = v.get("restart_count", 0) + 1
            v["last_restarted_at"] = _utcnow_iso()
            data["stats"]["total_restarts"] = data["stats"].get("total_restarts", 0) + 1

    def increment_miner_strike(self, vps_id: str) -> int:
        with self._transaction() as data:
            v = data["vps"].get(vps_id)
            if not v:
                return 0
            v["miner_strikes"] = v.get("miner_strikes", 0) + 1
            return v["miner_strikes"]

    def reset_miner_strikes(self, vps_id: str) -> None:
        self.update_vps(vps_id, {"miner_strikes": 0})

    # ------------------------------------------------------------------
    # User operations
    # ------------------------------------------------------------------

    def upsert_user(self, user_id: int | str, username: str = "") -> None:
        uid = str(user_id)
        with self._transaction() as data:
            u = data["users"].get(uid, {})
            u["user_id"] = uid
            if username:
                u["username"] = username
            u.setdefault("first_seen", _utcnow_iso())
            u.setdefault("banned", False)
            u.setdefault("ban_reason", "")
            u.setdefault("vps_count_lifetime", 0)
            data["users"][uid] = u

    def is_user_banned(self, user_id: int | str) -> bool:
        with self._transaction() as data:
            return data["users"].get(str(user_id), {}).get("banned", False)

    def ban_user(self, user_id: int | str, reason: str = "") -> bool:
        with self._transaction() as data:
            uid = str(user_id)
            u = data["users"].setdefault(uid, {"user_id": uid, "first_seen": _utcnow_iso()})
            was_banned = u.get("banned", False)
            u["banned"] = True
            u["ban_reason"] = reason
            u["banned_at"] = _utcnow_iso()
            return not was_banned

    def unban_user(self, user_id: int | str) -> bool:
        with self._transaction() as data:
            uid = str(user_id)
            u = data["users"].get(uid)
            if not u:
                return False
            was_banned = u.get("banned", False)
            u["banned"] = False
            u["ban_reason"] = ""
            u.pop("banned_at", None)
            return was_banned

    def list_banned_users(self) -> List[Dict[str, Any]]:
        with self._transaction() as data:
            return [dict(u) for u in data["users"].values() if u.get("banned")]

    # ------------------------------------------------------------------
    # Admin / settings / stats
    # ------------------------------------------------------------------

    def add_admin(self, user_id: int | str) -> bool:
        with self._transaction() as data:
            uid = str(user_id)
            if uid in data["admins"]:
                return False
            data["admins"].append(uid)
            return True

    def remove_admin(self, user_id: int | str) -> bool:
        with self._transaction() as data:
            uid = str(user_id)
            if uid not in data["admins"]:
                return False
            data["admins"].remove(uid)
            return True

    def list_admins(self) -> List[str]:
        with self._transaction() as data:
            return list(data["admins"])

    def set_setting(self, key: str, value: Any) -> None:
        with self._transaction() as data:
            data["settings"][key] = value

    def get_setting(self, key: str, default: Any = None) -> Any:
        with self._transaction() as data:
            return data["settings"].get(key, default)

    def increment_stat(self, key: str, amount: int = 1) -> None:
        with self._transaction() as data:
            data["stats"][key] = data["stats"].get(key, 0) + amount

    def get_stat(self, key: str, default: int = 0) -> int:
        with self._transaction() as data:
            return int(data["stats"].get(key, default))

    # ------------------------------------------------------------------
    # Backup / restore
    # ------------------------------------------------------------------

    def snapshot(self) -> Dict[str, Any]:
        with self._transaction() as data:
            return json.loads(json.dumps(data))  # deep copy

    def restore(self, snapshot: Dict[str, Any]) -> None:
        if not isinstance(snapshot, dict):
            raise ValueError("snapshot must be a dict")
        if "vps" not in snapshot or "schema_version" not in snapshot:
            raise ValueError("snapshot does not look like a zenvps database")
        with self._transaction() as data:
            data.clear()
            data.update(json.loads(json.dumps(snapshot)))

    def export_json(self) -> str:
        return json.dumps(self.snapshot(), indent=2, sort_keys=True)
