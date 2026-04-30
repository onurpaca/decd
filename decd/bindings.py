"""State bindings for keys and dials.

A `Bind` ties a key on the deck to an external value (currently: a Home
Assistant entity's `state`). When the value changes, the key re-renders
with the matching icon/label.

Config shape:

    bind:
      source: ha            # name of a configured source (default: "ha")
      entity: light.office
      states:
        on:  { icon: icons/ha/bulb-on.png,  label: "On" }
        off: { icon: icons/ha/bulb-off.png, label: "Off" }
      default: { icon: icons/ha/bulb-unknown.png, label: "?" }

The `BindManager` owns the subscription wiring: it registers a single
listener per source at install time, caches the latest value per
(source, entity), and on each change asks the deck to redraw the affected
keys *if and only if* their page is currently active. On page activation,
the deck queries the manager for the effective (icon, label) of each
bound key and renders from cache — guaranteeing the deck never shows
stale state.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass, field
from typing import Any, Callable

log = logging.getLogger("decd.bindings")


@dataclass
class Matcher:
    """One predicate over a state value plus the override to apply on match."""
    op: str                                 # equals|gt|gte|lt|lte|in|regex
    value: Any                              # comparison value (compiled re for regex)
    override: dict[str, Any]                # icon/label/text on match

    def test(self, raw: Any) -> bool:
        v = _extract_state_value(raw)
        if v is None and self.op != "equals":
            return False
        try:
            if self.op == "equals":
                return _normalize_state_key(v) == _normalize_state_key(self.value)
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


def parse_matchers(data: Any) -> list[Matcher]:
    """Parse a `matchers:` list. Each item is one operator + override dict.

    Recognized operators: equals, in, regex, gt, gte, lt, lte. Unknown keys
    in the item are treated as override fields (`icon`, `label`, `text`).
    """
    out: list[Matcher] = []
    if not isinstance(data, list):
        return out
    ops = {"equals", "in", "regex", "gt", "gte", "lt", "lte"}
    for item in data:
        if not isinstance(item, dict):
            continue
        op_key = next((k for k in item if k in ops), None)
        if op_key is None:
            continue
        value = item[op_key]
        if op_key == "regex":
            try:
                value = re.compile(str(value))
            except re.error as exc:
                log.warning("bad regex in matcher: %s", exc)
                continue
        override = {k: v for k, v in item.items() if k not in ops}
        out.append(Matcher(op=op_key, value=value, override=override))
    return out


@dataclass
class Bind:
    source: str
    # Selector: HA uses `entity`, generic WS uses `path`. Exactly one is set.
    entity: str = ""
    path: str = ""
    # Map state value (lowercased str) to override dict (icon/label/text).
    states: dict[str, dict[str, Any]] = field(default_factory=dict)
    # Ordered predicate matchers (regex, numeric ranges, `in`, etc.).
    # Evaluated before `states`; first match wins.
    matchers: list[Matcher] = field(default_factory=list)
    # Fallback when value is unknown or no matcher / state hits.
    default: dict[str, Any] = field(default_factory=dict)
    # Top-level text template. Per-state `text` in `states`/`default`
    # overrides this. Placeholders: `{state}`, `{value}`, and any
    # attribute key from a HA state dict (e.g. `{unit_of_measurement}`).
    text: str | None = None
    # Action sequence run on every value change (any transition).
    on_change: list[dict[str, Any]] = field(default_factory=list)
    # Progress-bar overlay spec. Truthy → render a bar at the bottom of
    # the key. Either a `bool` (assume value is 0–100) or a dict with
    # `min:`, `max:`, `attribute:` (read from HA state's attributes
    # instead of the top-level state), and optional `color:`.
    bar: Any = None

    @property
    def selector(self) -> str:
        """The string used to key this bind's value cache and routing."""
        return self.path or self.entity

    def resolve(self, value: Any) -> tuple[str | None, str | None]:
        """Return (icon, label) for the given value, applying any text template."""
        override = self._select_override(value)
        icon = override.get("icon")
        template = override.get("text", self.text)
        if template:
            label = _format_text(template, value)
        else:
            label = override.get("label")
        return icon, label

    def _select_override(self, value: Any) -> dict[str, Any]:
        if value is None:
            return self.default
        # Matchers first (richer predicates), then exact state map, then default.
        for m in self.matchers:
            if m.test(value):
                return m.override
        key = self._extract_state(value)
        if key in self.states:
            return self.states[key]
        return self.default

    def resolve_extras(self, value: Any) -> dict[str, Any]:
        """Return per-state visual override extras: tint, bg_color.

        Looked up from the per-state override dict, falling back to the
        bind's `default:`. Returns {} when nothing is configured.
        """
        override = self._select_override(value) if value is not None else self.default
        out: dict[str, Any] = {}
        for k in ("tint", "bg_color"):
            if k in override:
                out[k] = override[k]
        return out

    def resolve_bar(self, value: Any) -> tuple[float | None, str]:
        """Compute a 0.0-1.0 fill percent + color from `bar:` config.

        Returns (None, default_color) when no bar is configured or the
        value isn't numeric. Per-state `bar:` overrides the top-level one;
        per-state `bar_color:` overrides the default color.
        """
        override = self._select_override(value) if value is not None else self.default
        spec = override.get("bar", self.bar)
        color = override.get("bar_color", "#4ea1ff")
        if not spec:
            return None, color
        if isinstance(spec, dict):
            attribute = spec.get("attribute")
            min_v = float(spec.get("min", 0))
            max_v = float(spec.get("max", 100))
            color = spec.get("color", color)
        else:
            attribute = None
            min_v, max_v = 0.0, 100.0

        raw: Any
        if attribute and isinstance(value, dict):
            raw = (value.get("attributes") or {}).get(attribute)
        else:
            raw = _extract_state_value(value)
        try:
            n = float(raw)
        except (TypeError, ValueError):
            return None, color
        if max_v == min_v:
            return None, color
        return max(0.0, min(1.0, (n - min_v) / (max_v - min_v))), color

    def transitions(self, prev: Any, new: Any) -> list[dict[str, Any]]:
        """Build the action sequence for a value transition.

        Concatenates: `on_exit` of the previous override, `on_enter` of the
        new override, then the bind's top-level `on_change`. Returns [] if
        the value didn't actually change (or hasn't been seen before — we
        don't fire enter actions on the very first observation, which would
        spam the deck on every reload / reconnect snapshot).
        """
        if prev is None:
            return []  # initial-state fetch: don't fire enter actions
        if prev == new:
            return []
        out: list[dict[str, Any]] = []
        prev_override = self._select_override(prev)
        for a in prev_override.get("on_exit") or []:
            if isinstance(a, dict):
                out.append(a)
        new_override = self._select_override(new)
        for a in new_override.get("on_enter") or []:
            if isinstance(a, dict):
                out.append(a)
        for a in self.on_change:
            out.append(a)
        return out

    @staticmethod
    def _extract_state(value: Any) -> str:
        if isinstance(value, dict) and "state" in value:
            return str(value["state"]).lower()
        return str(value).lower()


def _extract_state_value(value: Any) -> Any:
    if isinstance(value, dict) and "state" in value:
        return value["state"]
    return value


def _format_text(template: str, value: Any) -> str:
    """Format a template against a value. Missing placeholders are left in place."""
    ctx: dict[str, Any] = {}
    if isinstance(value, dict):
        state = value.get("state", "")
        ctx["state"] = state
        ctx["value"] = state
        attrs = value.get("attributes")
        if isinstance(attrs, dict):
            ctx.update({str(k): v for k, v in attrs.items()})
    else:
        s = "" if value is None else str(value)
        ctx["state"] = s
        ctx["value"] = s
    try:
        return template.format_map(_LooseDict(ctx))
    except Exception:
        return template


class _LooseDict(dict):
    """`format_map` helper that leaves unknown keys as `{key}` instead of raising."""
    def __missing__(self, key: str) -> str:
        return "{" + key + "}"


def _normalize_state_key(k: Any) -> str:
    # YAML 1.1 (PyYAML default) coerces unquoted on/off/yes/no into bools.
    # HA reports states as "on"/"off"/"unknown"/etc., so map booleans back
    # to the conventional names.
    if k is True:
        return "on"
    if k is False:
        return "off"
    return str(k).lower()


def parse_bind(data: Any) -> Bind | None:
    if not isinstance(data, dict):
        return None
    entity = data.get("entity")
    path = data.get("path")
    if not entity and not path:
        return None
    raw_states = data.get("states") or {}
    states: dict[str, dict[str, Any]] = {}
    if isinstance(raw_states, dict):
        for k, v in raw_states.items():
            if isinstance(v, dict):
                states[_normalize_state_key(k)] = v
    default = data.get("default") if isinstance(data.get("default"), dict) else {}
    text = data.get("text")
    on_change = data.get("on_change") or []
    if not isinstance(on_change, list):
        on_change = []
    return Bind(
        source=str(data.get("source", "ha")),
        entity=str(entity or ""),
        path=str(path or ""),
        states=states,
        matchers=parse_matchers(data.get("matchers")),
        default=default or {},
        text=str(text) if text else None,
        on_change=[a for a in on_change if isinstance(a, dict)],
        bar=data.get("bar"),
    )


_MISSING: Any = object()


def _get_path(obj: Any, path: str) -> Any:
    """Walk a dotted path: `$.foo.bar.0` (JSONPath-lite). Returns `_MISSING`
    if the path does not exist in `obj` (distinguishes "not present in this
    message" from "present and explicitly null")."""
    if path.startswith("$."):
        path = path[2:]
    elif path.startswith("$"):
        path = path[1:]
    cur: Any = obj
    for part in path.split("."):
        if not part:
            continue
        if isinstance(cur, list):
            try:
                cur = cur[int(part)]
            except (ValueError, IndexError):
                return _MISSING
        elif isinstance(cur, dict):
            if part not in cur:
                return _MISSING
            cur = cur[part]
        else:
            return _MISSING
    return cur


# Subscriber target: a key on a page or a dial on a page.
# Tag distinguishes which redraw callback the manager invokes.
@dataclass
class _Sub:
    page_idx: int
    kind: str          # "key" or "dial"
    locator: Any        # tuple[int,int] for key, int (dial index) for dial
    bind: Bind


class BindManager:
    """Tracks bound state across HA + generic sources, demultiplexes to keys
    and dials, and triggers per-target redraws.

    Holds one listener per unique source. HA-typed sources deliver typed
    state-change callbacks; generic sources deliver raw text messages, and
    the manager evaluates each subscribed bind's `path` against the parsed
    JSON to extract the new value.
    """

    def __init__(
        self,
        sources: dict[str, Any],
        redraw_key: Callable[[int, tuple[int, int], str | None, str | None], None],
        redraw_dial: Callable[[int, int, str | None, str | None], None] | None = None,
        fire: Callable[[list[dict[str, Any]]], None] | None = None,
    ) -> None:
        self.sources = sources
        self._redraw_key = redraw_key
        self._redraw_dial = redraw_dial
        self._fire = fire
        # (source_name, selector) → list of subscribers
        self._subs: dict[tuple[str, str], list[_Sub]] = {}
        # latest value by (source_name, selector)
        self._values: dict[tuple[str, str], Any] = {}
        self._active_page: int | None = None

    def install(self, pages: list[Any]) -> None:
        """Walk pages, build the subscription map, register source listeners."""
        for i, page in enumerate(pages):
            for key in page.keys:
                bind = getattr(key, "bind", None)
                if bind is None:
                    continue
                self._subs.setdefault((bind.source, bind.selector), []).append(
                    _Sub(page_idx=i, kind="key", locator=key.position, bind=bind)
                )
            for dial in getattr(page, "dials", []) or ():
                bind = getattr(dial, "bind", None)
                if bind is None:
                    continue
                self._subs.setdefault((bind.source, bind.selector), []).append(
                    _Sub(page_idx=i, kind="dial", locator=dial.index, bind=bind)
                )
        # Register one listener per unique bound source.
        used = {sname for (sname, _) in self._subs}
        for sname in used:
            src = self.sources.get(sname)
            if src is None:
                log.warning("bind references unknown source %r — targets will use static fallback", sname)
                continue
            if hasattr(src, "on_state_change"):
                src.on_state_change(
                    lambda entity, state, _name=sname:
                        self._on_state(_name, entity, state)
                )
            elif hasattr(src, "on_message"):
                src.on_message(
                    lambda raw, _name=sname: self._on_message(_name, raw)
                )
            else:
                log.warning("source %r exposes no event API; bind has no live data", sname)

    def set_active_page(self, page_idx: int) -> None:
        self._active_page = page_idx

    def effective(self, page_idx: int, key: Any) -> tuple[str | None, str | None]:
        """Return (icon, label) for a key, applying any bound state."""
        bind: Bind | None = getattr(key, "bind", None)
        if bind is None:
            return key.icon, key.label
        value = self._values.get((bind.source, bind.selector))
        icon, label = bind.resolve(value)
        return (icon if icon is not None else key.icon,
                label if label is not None else key.label)

    def effective_bar(self, page_idx: int, key: Any) -> tuple[float | None, str]:
        """Return (bar_pct, bar_color) for the key — both None when no bar."""
        bind: Bind | None = getattr(key, "bind", None)
        if bind is None:
            return None, "#4ea1ff"
        value = self._values.get((bind.source, bind.selector))
        return bind.resolve_bar(value)

    def effective_extras(self, page_idx: int, key: Any) -> dict[str, Any]:
        """Return per-state visual extras (tint, bg_color)."""
        bind: Bind | None = getattr(key, "bind", None)
        if bind is None:
            return {}
        value = self._values.get((bind.source, bind.selector))
        return bind.resolve_extras(value)

    def effective_dial(self, page_idx: int, dial: Any) -> tuple[str | None, str | None]:
        bind: Bind | None = getattr(dial, "bind", None)
        if bind is None:
            return dial.icon, dial.label
        value = self._values.get((bind.source, bind.selector))
        icon, label = bind.resolve(value)
        return (icon if icon is not None else dial.icon,
                label if label is not None else dial.label)

    # --- listener entry points -------------------------------------------

    def _on_state(self, source_name: str, entity_id: str, value: Any) -> None:
        """HA-typed callback: one event per state change with the entity_id."""
        self._dispatch(source_name, entity_id, value)

    def _on_message(self, source_name: str, raw: str) -> None:
        """Generic-WS callback: parse JSON and re-evaluate every subscribed
        bind for this source, dispatching when its value changes."""
        try:
            data = json.loads(raw)
        except (ValueError, TypeError):
            return
        for (sname, selector), _ in list(self._subs.items()):
            if sname != source_name:
                continue
            value = _get_path(data, selector)
            if value is _MISSING:
                # This message doesn't carry our path; ignore (don't reset
                # the cached value to "unknown").
                continue
            if value == self._values.get((sname, selector)):
                continue
            self._dispatch(sname, selector, value)

    def _dispatch(self, source_name: str, selector: str, value: Any) -> None:
        sk = (source_name, selector)
        prev = self._values.get(sk)
        had_prev = sk in self._values
        self._values[sk] = value

        # Fire transition actions even if no key on the active page is
        # currently bound to this — e.g. the bind exists on a different
        # page but its on_enter triggers a `change_page`.
        if had_prev and self._fire is not None:
            for sub in self._subs.get(sk, ()):
                actions = sub.bind.transitions(prev, value)
                if actions:
                    try:
                        self._fire(actions)
                    except Exception:
                        log.exception("bind transition fire failed for %s/%s",
                                      source_name, selector)

        if self._active_page is None:
            return
        for sub in self._subs.get(sk, ()):
            if sub.page_idx != self._active_page:
                continue
            icon, label = sub.bind.resolve(value)
            try:
                if sub.kind == "key":
                    self._redraw_key(sub.page_idx, sub.locator, icon, label)
                elif sub.kind == "dial" and self._redraw_dial is not None:
                    self._redraw_dial(sub.page_idx, sub.locator, icon, label)
            except Exception:
                log.exception("redraw failed for %s/%s", source_name, selector)
