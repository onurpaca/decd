"""Tests for CLI subcommands."""

from __future__ import annotations

import io
import tempfile
import textwrap
from contextlib import redirect_stdout

import pytest

from decd.cli import (
    build_parser,
    cmd_list_actions,
    cmd_list_sources,
    cmd_list_widgets,
    cmd_validate,
)


def _write_cfg(text: str) -> str:
    with tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False) as f:
        f.write(textwrap.dedent(text))
        return f.name


def test_parser_subcommands():
    p = build_parser()
    args = p.parse_args(["validate", "/tmp/x.yaml"])
    assert args.cmd == "validate"
    assert args.path == "/tmp/x.yaml"


def test_list_actions_prints():
    buf = io.StringIO()
    with redirect_stdout(buf):
        rc = cmd_list_actions()
    assert rc == 0
    assert "shell" in buf.getvalue()


def test_list_widgets_prints():
    buf = io.StringIO()
    with redirect_stdout(buf):
        rc = cmd_list_widgets()
    out = buf.getvalue()
    assert "clock" in out
    assert "weather" in out


def test_list_sources_prints():
    buf = io.StringIO()
    with redirect_stdout(buf):
        rc = cmd_list_sources()
    out = buf.getvalue()
    assert "home_assistant" in out
    assert "websocket" in out


def test_validate_clean():
    p = _write_cfg("""
        device: { brightness: 50 }
        pages:
          - name: Home
            id: 1
            keys:
              - position: [0, 0]
                icon: ghostty.png      # bundled
                actions:
                  - type: shell
                    command: 'true'
    """)
    rc = cmd_validate(p)
    assert rc == 0


def test_validate_catches_unknown_action():
    p = _write_cfg("""
        pages:
          - name: P
            id: 1
            keys:
              - position: [0, 0]
                actions:
                  - type: not_a_real_action
    """)
    buf = io.StringIO()
    with redirect_stdout(buf):
        rc = cmd_validate(p)
    assert rc == 1
    assert "not_a_real_action" in buf.getvalue()


def test_validate_catches_missing_icon():
    p = _write_cfg("""
        pages:
          - name: P
            id: 1
            keys:
              - position: [0, 0]
                icon: nope-not-real.png
    """)
    buf = io.StringIO()
    with redirect_stdout(buf):
        rc = cmd_validate(p)
    assert rc == 1
    assert "nope-not-real.png" in buf.getvalue()


def test_validate_catches_undefined_bind_source():
    p = _write_cfg("""
        pages:
          - name: P
            id: 1
            keys:
              - position: [0, 0]
                bind:
                  source: ghost
                  entity: light.x
    """)
    buf = io.StringIO()
    with redirect_stdout(buf):
        rc = cmd_validate(p)
    assert rc == 1
    assert "ghost" in buf.getvalue()


def test_validate_catches_unknown_widget():
    p = _write_cfg("""
        pages:
          - name: P
            id: 1
            keys:
              - position: [0, 0]
                widget:
                  type: not_a_widget
    """)
    buf = io.StringIO()
    with redirect_stdout(buf):
        rc = cmd_validate(p)
    assert rc == 1
    assert "not_a_widget" in buf.getvalue()


def test_validate_catches_oob_position():
    p = _write_cfg("""
        pages:
          - name: P
            id: 1
            keys:
              - position: [5, 0]      # only 0..3 in x
    """)
    buf = io.StringIO()
    with redirect_stdout(buf):
        rc = cmd_validate(p)
    assert rc == 1
    assert "outside 4x2 grid" in buf.getvalue()
