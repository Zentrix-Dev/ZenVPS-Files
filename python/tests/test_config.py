"""Unit tests for zenvps.config."""

import os
import pytest

from zenvps.config import Config, ConfigError, load_config


def test_missing_token(monkeypatch):
    # Clear all relevant env vars
    for k in list(os.environ):
        if k in ("DISCORD_TOKEN", "OWNER_IDS", "ADMIN_IDS"):
            monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("DISCORD_TOKEN", "")
    monkeypatch.setenv("OWNER_IDS", "")
    with pytest.raises(ConfigError, match="DISCORD_TOKEN"):
        load_config()


def test_invalid_token(monkeypatch):
    monkeypatch.setenv("DISCORD_TOKEN", "short")
    monkeypatch.setenv("OWNER_IDS", "100000000000000001")
    with pytest.raises(ConfigError, match="DISCORD_TOKEN"):
        load_config()


def test_missing_owner_ids(monkeypatch):
    monkeypatch.setenv("DISCORD_TOKEN", "A" * 60)
    monkeypatch.setenv("OWNER_IDS", "")
    with pytest.raises(ConfigError, match="OWNER_IDS"):
        load_config()


def test_valid_minimal(monkeypatch):
    monkeypatch.setenv("DISCORD_TOKEN", "A" * 60)
    monkeypatch.setenv("OWNER_IDS", "100000000000000001,100000000000000002")
    cfg = load_config()
    assert cfg.discord_token == "A" * 60
    assert cfg.owner_ids == [100000000000000001, 100000000000000002]
    assert cfg.brand_name == "ZenVPS"


def test_invalid_owner_id(monkeypatch):
    monkeypatch.setenv("DISCORD_TOKEN", "A" * 60)
    monkeypatch.setenv("OWNER_IDS", "not-a-number")
    with pytest.raises(ConfigError, match="Invalid Discord user ID"):
        load_config()


def test_invalid_brand_name(monkeypatch):
    monkeypatch.setenv("DISCORD_TOKEN", "A" * 60)
    monkeypatch.setenv("OWNER_IDS", "100000000000000001")
    monkeypatch.setenv("BRAND_NAME", "")  # empty
    with pytest.raises(ConfigError, match="Invalid brand name"):
        load_config()


def test_embed_color_normalization(monkeypatch):
    monkeypatch.setenv("DISCORD_TOKEN", "A" * 60)
    monkeypatch.setenv("OWNER_IDS", "100000000000000001")
    monkeypatch.setenv("EMBED_COLOR", "#FF5733")
    cfg = load_config()
    assert cfg.embed_color_hex == "#ff5733"
    assert cfg.embed_color == 0xFF5733
