"""Hotkey action — sends a key chord to the active window.

Backend selection (first that works):
  1. `wtype`   — Wayland virtual-keyboard protocol
  2. `xdotool` — X11 only
  3. `ydotool` — uinput-based, needs ydotoold service
  4. /dev/uinput direct (Python) — fallback when none of the above is
     installed; we open /dev/uinput ourselves and inject scancodes. The
     user just needs to be in the `input` group, which is the default
     on modern Fedora/Arch.

Each backend speaks a different language, so we translate the simple
`ctrl+shift+Tab` config syntax to whichever wins.
"""

from __future__ import annotations

import logging

from decd.actions import Action, register_action
from decd.actions._run import run_exec, which_any
from decd.actions._uinput import UInputKeyboard, lookup as uinput_lookup

log = logging.getLogger("decd.actions.hotkey")

# Modifier names → wtype's keysym names. Anything unknown is passed
# through (Pillow-style: trust the user knows their keysym).
_WTYPE_MODS = {
    "ctrl": "ctrl", "control": "ctrl",
    "shift": "shift",
    "alt": "alt", "meta": "logo", "super": "logo", "win": "logo",
}
_MODIFIER_NAMES = {"ctrl", "control", "shift", "alt", "meta", "super", "win", "logo"}


def _parse_chord(keys: str) -> tuple[list[str], str]:
    """Split `ctrl+shift+Tab` into (modifiers, final key). Trailing token
    is the actual press; everything before is held during it."""
    parts = [p.strip() for p in keys.split("+") if p.strip()]
    if not parts:
        return [], ""
    return parts[:-1], parts[-1]


@register_action("hotkey")
class HotkeyAction(Action):
    """Send a key chord. `repeat` fires the same chord N times so a single
    dial detent can produce a multi-line scroll without the user having
    to spam keys in the YAML."""

    def __init__(self, keys: str, repeat: int = 1, **kwargs: object) -> None:
        self.keys = keys
        self.repeat = max(1, int(repeat))

    async def execute(self, ctx: dict[str, object]) -> None:
        tool = which_any("wtype", "xdotool", "ydotool")
        if tool == "wtype":
            mods, key = _parse_chord(self.keys)
            argv: list[str] = ["wtype"]
            for m in mods:
                argv += ["-M", _WTYPE_MODS.get(m.lower(), m)]
            for _ in range(self.repeat):
                if key:
                    argv += ["-k", key]
            for m in reversed(mods):
                argv += ["-m", _WTYPE_MODS.get(m.lower(), m)]
            await run_exec(*argv)
            return
        if tool in ("xdotool", "ydotool"):
            for _ in range(self.repeat):
                await run_exec(tool, "key", self.keys)
            return

        # No external tool — try direct uinput injection.
        kb = UInputKeyboard.get()
        if kb is None:
            log.debug("no hotkey backend available (wtype/xdotool/ydotool, /dev/uinput)")
            return
        mods, key = _parse_chord(self.keys)
        mod_codes: list[int] = []
        for m in mods:
            code = uinput_lookup(m)
            if code is None:
                log.warning("hotkey: unknown modifier %r", m)
                return
            mod_codes.append(code)
        key_code = uinput_lookup(key) if key else None
        if key and key_code is None:
            log.warning("hotkey: unknown key %r", key)
            return
        for _ in range(self.repeat):
            kb.chord(mod_codes, key_code)
