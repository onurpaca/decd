"""Tests for Deck-runtime mode (modal overlay) state machine."""

from __future__ import annotations

import asyncio
import tempfile

import pytest

from decd.config import Config
from decd.daemon import Deck, load_pages


def _build_deck():
    """Three pages — index 0, 1 (chord layer), 2 (settings)."""
    p = tempfile.NamedTemporaryFile("w", suffix=".yaml", delete=False).name
    with open(p, "w") as f:
        f.write("""
device: { brightness: 50 }
pages:
  - name: Home
    id: home
    keys: [{position: [0,0], icon: i.png}]
  - name: Chord
    id: chord
    keys: [{position: [0,0], icon: c.png}]
  - name: Settings
    id: settings
    keys: [{position: [0,0], icon: s.png}]
""")
    cfg = Config.load(p)
    pages = load_pages(cfg)

    class Stub(Deck):
        def __init__(self, c): super().__init__(c); self.renders = 0
        def open(self): return False
        def render_page(self, page): self.renders += 1
        def upload_key(self, *a, **k): pass
        def upload_touchscreen(self, *a, **k): pass
        def set_brightness(self, l): pass

    deck = Stub(cfg); deck.set_pages(pages)
    return deck


@pytest.mark.asyncio
async def test_enter_and_exit_mode():
    deck = _build_deck()
    deck._page_index = 0
    deck.enter_mode("chord", timeout=0)
    assert deck.in_mode()
    assert deck._page_index == 1  # we navigated to chord
    deck.exit_mode()
    assert not deck.in_mode()
    assert deck._page_index == 0  # back to anchor


@pytest.mark.asyncio
async def test_mode_anchor_stays_across_modes():
    """Switching to a second mode while already in one keeps the original
    anchor (modes don't nest)."""
    deck = _build_deck()
    deck._page_index = 0
    deck.enter_mode("chord", timeout=0)
    deck.enter_mode("settings", timeout=0)
    assert deck._mode_anchor == 0
    deck.exit_mode()
    assert deck._page_index == 0  # back to original anchor, not chord


@pytest.mark.asyncio
async def test_mode_timeout_auto_exits():
    deck = _build_deck()
    deck._page_index = 0
    deck.enter_mode("chord", timeout=0.1)
    assert deck.in_mode()
    await asyncio.sleep(0.2)
    assert not deck.in_mode()
    assert deck._page_index == 0


@pytest.mark.asyncio
async def test_input_event_resets_mode_timer():
    deck = _build_deck()
    deck._page_index = 0
    deck.enter_mode("chord", timeout=0.2)
    # Keep poking the timer before it fires
    for _ in range(4):
        await asyncio.sleep(0.1)
        deck.restart_mode_timer_on_input()
    # 4 × 0.1 = 0.4s elapsed but timer was reset every 0.1s
    assert deck.in_mode()
    # Now stop poking; mode should exit on its own
    await asyncio.sleep(0.3)
    assert not deck.in_mode()


@pytest.mark.asyncio
async def test_change_page_clears_mode():
    """Non-mode navigation (regular change_page / folder / step) cancels
    any active modal overlay so the user doesn't get a phantom anchor."""
    deck = _build_deck()
    deck._page_index = 0
    deck.enter_mode("chord", timeout=0)
    assert deck.in_mode()
    deck.change_page("settings")
    assert not deck.in_mode()
    # Anchor was cleared; exit_mode is now a no-op
    deck.exit_mode()
    assert deck._page_index == 2


@pytest.mark.asyncio
async def test_mode_exit_on_action_flag():
    deck = _build_deck()
    deck._page_index = 0
    deck.enter_mode("chord", timeout=0, exit_on_action=False)
    assert deck.mode_exit_on_action() is False
    deck._page_index = 0  # reset for next test
    deck.exit_mode()

    deck.enter_mode("chord", timeout=0, exit_on_action=True)
    assert deck.mode_exit_on_action() is True
