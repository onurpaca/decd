"""Cooldown wrapper — runs a sub-sequence only if the cooldown has elapsed.

Use this when a button could be mashed and the resulting actions are
expensive or rate-limited (HTTP webhooks, system reboots, mic-toggle
shortcuts). The cooldown is keyed: actions with the same `key` share the
same cooldown timer across the daemon, so two buttons can debounce each
other if you give them the same key.
"""

from __future__ import annotations

import logging
import time
from typing import Any

from decd.actions import Action, get_action, register_action

log = logging.getLogger("decd.actions.cooldown")

# Module-level state: keyed → last_fire_monotonic.
_LAST_FIRE: dict[str, float] = {}


@register_action("cooldown")
class CooldownAction(Action):
    """Run `actions` if the named cooldown has elapsed; else skip silently.

    seconds : minimum interval between fires (required)
    key     : shared cooldown key (default: derived from the action list)
    actions : sequence to run when the cooldown allows
    """

    def __init__(
        self,
        seconds: float,
        actions: list[dict[str, Any]] | None = None,
        key: str = "",
        **kwargs: object,
    ) -> None:
        self.seconds = float(seconds)
        self.actions = [a for a in (actions or []) if isinstance(a, dict)]
        self.key = key or self._derive_key(self.actions)

    @staticmethod
    def _derive_key(actions: list[dict[str, Any]]) -> str:
        if not actions:
            return "<empty>"
        first = actions[0]
        return f"{first.get('type','?')}:{first.get('command','') or first.get('url','') or first.get('entity_id','')}"

    async def execute(self, ctx: dict[str, Any]) -> None:
        now = time.monotonic()
        last = _LAST_FIRE.get(self.key, 0.0)
        if now - last < self.seconds:
            log.debug("cooldown %r: %.2fs left, skipping", self.key, self.seconds - (now - last))
            return
        _LAST_FIRE[self.key] = now
        for spec in self.actions:
            atype = spec.get("type")
            if not atype:
                continue
            params = {k: v for k, v in spec.items() if k != "type"}
            try:
                action = get_action(atype, params)
            except (ValueError, TypeError) as exc:
                log.warning("cooldown: bad sub-action %r: %s", atype, exc)
                continue
            try:
                await action.execute(ctx)
            except Exception:
                log.exception("cooldown sub-action %s failed", atype)
