"""Tests for action implementations: notify, clipboard, http, cooldown,
mode/exit_mode."""

from __future__ import annotations

import asyncio
import time

import pytest

from decd.actions import get_action, registered_actions
from decd.actions.cooldown import _LAST_FIRE
from decd.actions.http import HTTPAction


def test_new_actions_registered():
    names = registered_actions()
    for n in ("notify", "clipboard", "http", "cooldown", "mode", "exit_mode"):
        assert n in names, f"action {n} should be registered"


# --- notify --------------------------------------------------------------

@pytest.mark.asyncio
async def test_notify_falls_back_silently_without_tool(monkeypatch):
    monkeypatch.setattr("decd.actions.notify.which_any", lambda *args: None)
    a = get_action("notify", {"summary": "hi"})
    await a.execute({})  # must not raise


@pytest.mark.asyncio
async def test_notify_invokes_tool_with_args(monkeypatch):
    captured = []

    async def fake_run(*argv, check=False):
        captured.append(argv)
        return 0

    monkeypatch.setattr("decd.actions.notify.which_any", lambda *a: "/bin/notify-send")
    monkeypatch.setattr("decd.actions.notify.run_exec", fake_run)
    a = get_action("notify", {
        "summary": "Build done",
        "body": "details",
        "urgency": "critical",
        "icon": "dialog-information",
        "expire_ms": 3000,
    })
    await a.execute({})
    assert len(captured) == 1
    argv = captured[0]
    assert argv[0] == "/bin/notify-send"
    assert "-u" in argv and "critical" in argv
    assert "-i" in argv and "dialog-information" in argv
    assert "-t" in argv and "3000" in argv
    assert "Build done" in argv and "details" in argv


# --- clipboard -----------------------------------------------------------

@pytest.mark.asyncio
async def test_clipboard_skips_empty_text():
    a = get_action("clipboard", {"text": ""})
    await a.execute({})  # must not raise; should not invoke any tool


@pytest.mark.asyncio
async def test_clipboard_picks_wlcopy_first(monkeypatch):
    """Order matters: wl-copy should be preferred over xclip/xsel when present."""
    monkeypatch.setattr("decd.actions.clipboard.which_any",
                        lambda *cands: cands[0])  # always pick first
    captured = {}

    class FakeProc:
        async def communicate(self, data):
            captured["argv"] = self.argv
            captured["data"] = data
        returncode = 0

    async def fake_create_subprocess_exec(*argv, **kw):
        p = FakeProc()
        p.argv = argv
        return p

    monkeypatch.setattr("asyncio.create_subprocess_exec", fake_create_subprocess_exec)
    a = get_action("clipboard", {"text": "hello"})
    await a.execute({})
    assert captured["argv"][0] == "wl-copy"
    assert captured["data"] == b"hello"


# --- http ----------------------------------------------------------------

def test_http_builds_json_body_and_header():
    a = HTTPAction(url="http://x", method="POST", json={"foo": "bar"})
    payload = a._build_payload()
    assert payload == b'{"foo": "bar"}'
    assert a.headers["Content-Type"] == "application/json"


def test_http_string_body_unchanged():
    a = HTTPAction(url="http://x", method="POST", body="raw text")
    assert a._build_payload() == b"raw text"


def test_http_dict_body_becomes_json():
    a = HTTPAction(url="http://x", method="POST", body={"a": 1})
    assert a._build_payload() == b'{"a": 1}'


@pytest.mark.asyncio
async def test_http_runs_request_in_executor(monkeypatch):
    called = []

    def fake_request(self):
        called.append(self.url)
        return 200

    monkeypatch.setattr(HTTPAction, "_do_request", fake_request)
    a = HTTPAction(url="http://example.invalid", method="GET")
    await a.execute({})
    assert called == ["http://example.invalid"]


# --- cooldown ------------------------------------------------------------

@pytest.mark.asyncio
async def test_cooldown_runs_first_call_skips_subsequent():
    _LAST_FIRE.clear()
    fires = []

    # Use a simple test action — register a stub
    from decd.actions import Action, register_action

    @register_action("__cd_stub")
    class Stub(Action):
        def __init__(self, **kw): pass
        async def execute(self, ctx):
            fires.append(time.monotonic())

    a = get_action("cooldown", {
        "seconds": 0.5,
        "key": "test_cd",
        "actions": [{"type": "__cd_stub"}],
    })
    await a.execute({})
    await a.execute({})  # within cooldown — skip
    assert len(fires) == 1
    # Wait out the cooldown
    await asyncio.sleep(0.55)
    await a.execute({})
    assert len(fires) == 2


@pytest.mark.asyncio
async def test_cooldown_shared_key_across_actions():
    _LAST_FIRE.clear()
    fires = []
    from decd.actions import Action, register_action

    @register_action("__cd_stub2")
    class Stub(Action):
        def __init__(self, **kw): pass
        async def execute(self, ctx):
            fires.append(1)

    a1 = get_action("cooldown", {
        "seconds": 1.0, "key": "shared",
        "actions": [{"type": "__cd_stub2"}],
    })
    a2 = get_action("cooldown", {
        "seconds": 1.0, "key": "shared",
        "actions": [{"type": "__cd_stub2"}],
    })
    await a1.execute({})
    await a2.execute({})  # blocked by shared key
    assert len(fires) == 1


# --- mode / exit_mode ----------------------------------------------------

class _ModeStubDeck:
    def __init__(self):
        self.entered = []
        self.exited = 0
    def enter_mode(self, page, timeout, exit_on_action):
        self.entered.append((page, timeout, exit_on_action))
    def exit_mode(self):
        self.exited += 1


@pytest.mark.asyncio
async def test_mode_action_calls_enter_mode():
    deck = _ModeStubDeck()
    a = get_action("mode", {"page": "chord", "timeout": "2s"})
    await a.execute({"deck": deck})
    assert deck.entered == [("chord", 2.0, True)]


@pytest.mark.asyncio
async def test_exit_mode_action_calls_exit():
    deck = _ModeStubDeck()
    a = get_action("exit_mode", {})
    await a.execute({"deck": deck})
    assert deck.exited == 1


def test_mode_parses_duration_strings():
    a = get_action("mode", {"page": "x", "timeout": "5m"})
    assert a.timeout == 300.0
    a2 = get_action("mode", {"page": "x", "timeout": 30})
    assert a2.timeout == 30.0
    a3 = get_action("mode", {"page": "x"})
    assert a3.timeout == 0.0
