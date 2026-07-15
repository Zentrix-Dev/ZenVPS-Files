"""Unit tests for zenvps.database."""

import json
import os
import tempfile
import threading
from pathlib import Path

import pytest

from zenvps.database import Database


@pytest.fixture
def db(tmp_path):
    return Database(tmp_path / "test.json")


def test_empty_db(db):
    assert db.count_total_vps() == 0
    assert db.list_all_vps() == []


def test_upsert_and_get(db):
    db.upsert_vps({
        "vps_id": "ABC12345",
        "owner_id": "100000000000000001",
        "container_id": "abc123",
        "os_image": "ubuntu:22.04",
        "memory_mb": 1024,
        "cpu_cores": 1.0,
        "disk_mb": 10240,
        "username": "uabcdef",
        "ssh_password": "pw",
        "root_password": "rpw",
        "status": "running",
        "created_at": "2026-07-13T10:00:00Z",
    })
    vps = db.get_vps("ABC12345")
    assert vps is not None
    assert vps["owner_id"] == "100000000000000001"


def test_remove(db):
    db.upsert_vps({"vps_id": "ABC12345", "owner_id": "1", "container_id": "c", "status": "running", "created_at": "2026-01-01T00:00:00Z"})
    assert db.remove_vps("ABC12345") is True
    assert db.get_vps("ABC12345") is None
    assert db.remove_vps("ABC12345") is False


def test_list_user_vps(db):
    for vid in ["AAA11111", "BBB22222", "CCC33333"]:
        db.upsert_vps({"vps_id": vid, "owner_id": "100000000000000001", "container_id": "c", "status": "running", "created_at": "2026-01-01T00:00:00Z"})
    db.upsert_vps({"vps_id": "DDD44444", "owner_id": "100000000000000002", "container_id": "c", "status": "running", "created_at": "2026-01-01T00:00:00Z"})
    user1 = db.list_user_vps("100000000000000001")
    user2 = db.list_user_vps("100000000000000002")
    assert len(user1) == 3
    assert len(user2) == 1


def test_ban_unban(db):
    db.upsert_user("100000000000000001", "alice")
    assert db.is_user_banned("100000000000000001") is False
    assert db.ban_user("100000000000000001", "mining") is True
    assert db.is_user_banned("100000000000000001") is True
    assert db.unban_user("100000000000000001") is True
    assert db.is_user_banned("100000000000000001") is False


def test_admins(db):
    assert db.add_admin("100000000000000001") is True
    assert db.add_admin("100000000000000001") is False  # already exists
    assert "100000000000000001" in db.list_admins()
    assert db.remove_admin("100000000000000001") is True
    assert db.remove_admin("100000000000000001") is False


def test_increment_restart(db):
    db.upsert_vps({"vps_id": "ABC12345", "owner_id": "1", "container_id": "c", "status": "running", "created_at": "2026-01-01T00:00:00Z"})
    db.increment_restart("ABC12345")
    db.increment_restart("ABC12345")
    vps = db.get_vps("ABC12345")
    assert vps["restart_count"] == 2
    assert db.get_stat("total_restarts") == 2


def test_miner_strikes(db):
    db.upsert_vps({"vps_id": "ABC12345", "owner_id": "1", "container_id": "c", "status": "running", "created_at": "2026-01-01T00:00:00Z"})
    assert db.increment_miner_strike("ABC12345") == 1
    assert db.increment_miner_strike("ABC12345") == 2
    assert db.increment_miner_strike("ABC12345") == 3


def test_concurrent_writes(db):
    """Spawn 20 threads, each upserting a different VPS.  All should succeed."""
    errors = []

    def worker(i):
        try:
            vid = f"T{i:07d}"
            db.upsert_vps({"vps_id": vid, "owner_id": str(i), "container_id": "c", "status": "running", "created_at": "2026-01-01T00:00:00Z"})
        except Exception as exc:
            errors.append(exc)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(20)]
    for t in threads: t.start()
    for t in threads: t.join()
    assert not errors
    assert db.count_total_vps() == 20


def test_backup_restore(db):
    db.upsert_vps({"vps_id": "ABC12345", "owner_id": "1", "container_id": "c", "status": "running", "created_at": "2026-01-01T00:00:00Z"})
    snap = db.snapshot()
    # Wipe
    db.remove_vps("ABC12345")
    assert db.count_total_vps() == 0
    # Restore
    db.restore(snap)
    assert db.count_total_vps() == 1
    assert db.get_vps("ABC12345") is not None
