"""Modal overlay actions.

`mode` switches to a page that auto-returns to the original (anchor) page:

- After `timeout` seconds of input inactivity (optional, 0 = no timeout).
- When `exit_mode` is run on the modal page (e.g. an "Esc" button).
- After running any action on the modal page, if `exit_on_action: true`
  (the default — keeps chord-style submenus snappy).

Unlike `folder`, `mode` does not push to the history stack: leaving via
`back` cleans up the modal anchor instead of popping a deeper history.
"""

from __future__ import annotations

import re
from typing import Any

from decd.actions import Action, register_action

_DURATION_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*(s|sec|m|min|h|hr)?\s*$", re.IGNORECASE)
_DURATION_MULT = {"s": 1, "sec": 1, "m": 60, "min": 60, "h": 3600, "hr": 3600, "": 1}


def _parse_duration(value: Any, default: float = 0.0) -> float:
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        m = _DURATION_RE.match(value)
        if m:
            n = float(m.group(1))
            unit = (m.group(2) or "").lower()
            return n * _DURATION_MULT[unit]
    return default


@register_action("mode")
class ModeAction(Action):
    def __init__(
        self,
        page: Any,
        timeout: Any = 0,
        exit_on_action: bool = True,
        **kwargs: object,
    ) -> None:
        self.page = page
        self.timeout = _parse_duration(timeout)
        self.exit_on_action = bool(exit_on_action)

    async def execute(self, ctx: dict[str, Any]) -> None:
        deck = ctx.get("deck")
        if deck is None:
            return
        deck.enter_mode(self.page, timeout=self.timeout,
                        exit_on_action=self.exit_on_action)


@register_action("exit_mode")
class ExitModeAction(Action):
    def __init__(self, **kwargs: object) -> None:
        pass

    async def execute(self, ctx: dict[str, Any]) -> None:
        deck = ctx.get("deck")
        if deck is None:
            return
        deck.exit_mode()
