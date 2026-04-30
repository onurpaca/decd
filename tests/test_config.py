"""Tests for decd.config."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

import pytest
import yaml

from decd.config import Config, resolve_icon


def _write(yaml_str: str) -> str:
    with tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False) as f:
        f.write(yaml_str)
        return f.name


def test_loads_pages():
    p = _write("pages: [{name: Home, id: 1, keys: []}]")
    cfg = Config.load(p)
    assert len(cfg.pages()) == 1
    assert cfg.pages()[0]["id"] == 1


def test_brightness_default():
    p = _write("pages: []")
    cfg = Config.load(p)
    assert cfg.brightness() == 100


def test_brightness_custom():
    p = _write("device: {brightness: 42}\npages: []")
    cfg = Config.load(p)
    assert cfg.brightness() == 42


def test_sources_returns_list_when_set():
    p = _write("""
sources:
  - {name: ha, type: home_assistant, url: ws://x, token_env: HA_TOKEN}
  - {name: hub, type: websocket, url: ws://y}
pages: []
""")
    cfg = Config.load(p)
    s = cfg.sources()
    assert len(s) == 2
    assert {x["name"] for x in s} == {"ha", "hub"}


def test_legacy_ha_block_translates_to_source():
    """BC: an old `ha:` block is auto-converted to a single home_assistant source."""
    p = _write("ha: {url: 'wss://h/api/ws', token_env: HA_TOKEN}\npages: []")
    cfg = Config.load(p)
    s = cfg.sources()
    assert len(s) == 1
    assert s[0]["type"] == "home_assistant"
    assert s[0]["name"] == "ha"


def test_no_sources():
    p = _write("pages: []")
    cfg = Config.load(p)
    assert cfg.sources() == []


def test_triggers():
    p = _write("""
triggers:
  - {source: ha, event: x, actions: []}
pages: []
""")
    cfg = Config.load(p)
    assert len(cfg.triggers()) == 1


def test_resolve_icon_absolute(tmp_path):
    icon = tmp_path / "x.png"
    icon.write_bytes(b"")
    assert resolve_icon(str(icon), tmp_path) == icon


def test_resolve_icon_relative_to_config_dir(tmp_path):
    (tmp_path / "icons").mkdir()
    icon = tmp_path / "icons" / "x.png"
    icon.write_bytes(b"")
    assert resolve_icon("icons/x.png", tmp_path) == icon


def test_resolve_icon_falls_back_to_bundled(tmp_path):
    # ghostty.png ships in decd/assets/icons/
    p = resolve_icon("ghostty.png", tmp_path)
    assert p is not None and p.exists()


def test_resolve_icon_returns_none_for_missing(tmp_path):
    assert resolve_icon("nope-not-here.png", tmp_path) is None
