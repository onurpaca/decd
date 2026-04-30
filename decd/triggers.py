"""Source events → action sequences.

A trigger declares "when this event/message fires on this source, run
these actions". Two flavours, picked by the source type:

- **HA-typed source** (`event:` set) — subscribes to that HA event type
  via `on_event()`. Optional `when:` is a flat-dict filter against
  `event.data` (string-compared for forgiving YAML int/str).
- **Generic WebSocket source** (`match:` set) — registers `on_message`,
  parses each inbound JSON, evaluates the conditions list (all AND).

Config:

    triggers:
      # HA path
      - source: ha
        event: automation_triggered
        when: { id: doorbell_pressed }
        actions:
          - type: change_page
            page: doorbell

      # Generic WS path
      - source: my_hub
        match:
          - { path: $.event_type, equals: alarm }
          - { path: $.severity, gte: 3 }
        actions:
          - type: shell
            command: notify-send Alarm
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from typing import Any, Callable

from decd.bindings import _MISSING, _get_path

log = logging.getLogger("decd.triggers")


_OPS = {"equals", "in", "regex", "gt", "gte", "lt", "lte"}


@dataclass
class Condition:
    """One predicate over a JSON-path-extracted value from an inbound message."""
    path: str
    op: str
    value: Any   # compiled re for regex op

    def test(self, data: Any) -> bool:
        v = _get_path(data, self.path)
        if v is _MISSING:
            return False
        try:
            if self.op == "equals":
                return str(v) == str(self.value)
            if self.op == "in":
                return v in self.value
            if self.op == "regex":
                return self.value.search(str(v)) is not None
            n = float(v)
            t = float(self.value)
            return {
                "gt": n > t, "gte": n >= t, "lt": n < t, "lte": n <= t,
            }.get(self.op, False)
        except (ValueError, TypeError):
            return False


def _parse_condition(item: Any) -> Condition | None:
    if not isinstance(item, dict):
        return None
    path = item.get("path")
    if not path:
        return None
    op = next((k for k in item if k in _OPS), None)
    if op is None:
        return None
    value = item[op]
    if op == "regex":
        try:
            value = re.compile(str(value))
        except re.error as exc:
            log.warning("bad regex in trigger condition: %s", exc)
            return None
    return Condition(path=str(path), op=op, value=value)


@dataclass
class Trigger:
    source: str
    event: str = ""                # HA event_type; "" means generic path-match
    when: dict[str, Any] = field(default_factory=dict)         # HA event.data filter
    match: list[Condition] = field(default_factory=list)        # generic JSON conditions
    actions: list[dict] = field(default_factory=list)


def parse_trigger(data: Any) -> Trigger | None:
    if not isinstance(data, dict):
        return None
    source = data.get("source")
    if not source:
        return None
    event = data.get("event") or ""
    raw_match = data.get("match") or []
    match: list[Condition] = []
    if isinstance(raw_match, list):
        for item in raw_match:
            c = _parse_condition(item)
            if c is not None:
                match.append(c)
    if not event and not match:
        # An always-fire trigger is almost certainly user error; require
        # at least one of `event:` (HA) or `match:` (generic).
        return None
    raw_actions = data.get("actions") or []
    actions = [a for a in raw_actions if isinstance(a, dict)] if isinstance(raw_actions, list) else []
    when = data.get("when") if isinstance(data.get("when"), dict) else {}
    return Trigger(
        source=str(source),
        event=str(event),
        when=when or {},
        match=match,
        actions=actions,
    )


def parse_triggers(data: Any) -> list[Trigger]:
    if not isinstance(data, list):
        return []
    out = []
    for item in data:
        t = parse_trigger(item)
        if t is not None:
            out.append(t)
    return out


class TriggerManager:
    def __init__(
        self,
        sources: dict[str, Any],
        fire: Callable[[list[dict]], None],
    ) -> None:
        self.sources = sources
        self._fire = fire
        self._triggers: list[Trigger] = []

    def install(self, triggers: list[Trigger]) -> None:
        self._triggers = list(triggers)
        for t in self._triggers:
            src = self.sources.get(t.source)
            if src is None:
                log.warning("trigger references unknown source %r — skipping", t.source)
                continue
            if t.event:
                # HA-typed: subscribe via on_event
                if not hasattr(src, "on_event"):
                    log.warning(
                        "trigger %r: source %r doesn't support `on_event`; needs `match:` instead",
                        t.event, t.source,
                    )
                    continue
                src.on_event(t.event, self._make_ha_handler(t))
            else:
                # Generic-WS: subscribe via on_message; eval conditions per message
                if not hasattr(src, "on_message"):
                    log.warning(
                        "trigger on %r: source has no on_message API",
                        t.source,
                    )
                    continue
                src.on_message(self._make_ws_handler(t))

    def _make_ha_handler(self, t: Trigger) -> Callable[[dict[str, Any]], None]:
        def handle(event: dict[str, Any]) -> None:
            data = event.get("data") or {}
            if t.when:
                # All `when:` keys must match the corresponding event.data
                # value (string compare for forgiving YAML int/str typing).
                for k, v in t.when.items():
                    if str(data.get(k)) != str(v):
                        return
            log.info("trigger fired: %s/%s", t.source, t.event)
            try:
                self._fire(t.actions)
            except Exception:
                log.exception("trigger action sequence failed")
        return handle

    def _make_ws_handler(self, t: Trigger) -> Callable[[str], None]:
        def handle(raw: str) -> None:
            try:
                data = json.loads(raw)
            except (ValueError, TypeError):
                return
            for cond in t.match:
                if not cond.test(data):
                    return
            log.info("trigger fired: %s (path-match, %d conds)",
                     t.source, len(t.match))
            try:
                self._fire(t.actions)
            except Exception:
                log.exception("trigger action sequence failed")
        return handle
