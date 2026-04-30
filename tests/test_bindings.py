"""Tests for decd.bindings: Bind parsing, resolution, matchers, JSON paths."""

from __future__ import annotations

import pytest

from decd.bindings import (
    Bind,
    BindManager,
    Matcher,
    _MISSING,
    _format_text,
    _get_path,
    _normalize_state_key,
    parse_bind,
    parse_matchers,
)


# --- parse_bind ----------------------------------------------------------

def test_parse_bind_minimal_entity():
    b = parse_bind({"entity": "light.x"})
    assert b is not None
    assert b.source == "ha"
    assert b.entity == "light.x"
    assert b.path == ""
    assert b.selector == "light.x"


def test_parse_bind_minimal_path():
    b = parse_bind({"source": "hub", "path": "$.foo"})
    assert b is not None
    assert b.source == "hub"
    assert b.path == "$.foo"
    assert b.selector == "$.foo"


def test_parse_bind_rejects_no_selector():
    assert parse_bind({"source": "ha"}) is None
    assert parse_bind(None) is None
    assert parse_bind("string") is None


def test_parse_bind_normalizes_yaml_booleans():
    b = parse_bind({
        "entity": "x",
        "states": {True: {"icon": "on.png"}, False: {"icon": "off.png"}},
    })
    assert b is not None
    assert "on" in b.states and "off" in b.states


# --- Bind.resolve --------------------------------------------------------

def test_resolve_state_map():
    b = parse_bind({
        "entity": "x",
        "states": {"on": {"icon": "on.png"}, "off": {"icon": "off.png"}},
    })
    assert b.resolve({"state": "on"}) == ("on.png", None)
    assert b.resolve({"state": "off"}) == ("off.png", None)


def test_resolve_default_for_unknown():
    b = parse_bind({
        "entity": "x",
        "states": {"on": {"icon": "on.png"}},
        "default": {"icon": "?.png"},
    })
    assert b.resolve({"state": "weird"}) == ("?.png", None)


def test_resolve_text_template_top_level():
    b = parse_bind({"entity": "sensor.t", "text": "{state}°C"})
    icon, label = b.resolve({"state": "22.5"})
    assert label == "22.5°C"


def test_resolve_text_template_per_state_overrides_top_level():
    b = parse_bind({
        "entity": "x",
        "text": "fallback",
        "states": {"on": {"text": "ACTIVE"}},
    })
    assert b.resolve({"state": "on"})[1] == "ACTIVE"
    assert b.resolve({"state": "off"})[1] == "fallback"


def test_resolve_text_with_ha_attributes():
    b = parse_bind({
        "entity": "light.x",
        "states": {"on": {"text": "on @ {brightness}%"}},
    })
    label = b.resolve({"state": "on", "attributes": {"brightness": 75}})[1]
    assert label == "on @ 75%"


def test_resolve_text_unknown_placeholder_kept_literal():
    """Robustness: unknown placeholders must not crash format()."""
    b = parse_bind({"entity": "x", "text": "{state} / {missing}"})
    label = b.resolve({"state": "1"})[1]
    assert label == "1 / {missing}"


# --- matchers ------------------------------------------------------------

def test_matchers_numeric_ordering():
    b = parse_bind({
        "entity": "sensor.t",
        "matchers": [
            {"gt": 25, "icon": "hot.png"},
            {"lt": 10, "icon": "cold.png"},
        ],
        "default": {"icon": "ok.png"},
    })
    assert b.resolve({"state": "30"})[0] == "hot.png"
    assert b.resolve({"state": "5"})[0] == "cold.png"
    assert b.resolve({"state": "20"})[0] == "ok.png"


def test_matcher_regex():
    b = parse_bind({
        "entity": "x",
        "matchers": [{"regex": "^err", "icon": "err.png"}],
        "default": {"icon": "?.png"},
    })
    assert b.resolve({"state": "error_42"})[0] == "err.png"
    assert b.resolve({"state": "ok"})[0] == "?.png"


def test_matcher_in():
    b = parse_bind({
        "entity": "x",
        "matchers": [{"in": ["red", "orange"], "icon": "warm.png"}],
        "default": {"icon": "?.png"},
    })
    assert b.resolve({"state": "red"})[0] == "warm.png"
    assert b.resolve({"state": "blue"})[0] == "?.png"


def test_matcher_priority_over_states():
    b = parse_bind({
        "entity": "x",
        "matchers": [{"gt": 100, "icon": "big.png"}],
        "states": {"on": {"icon": "on.png"}},
        "default": {"icon": "?.png"},
    })
    assert b.resolve({"state": "150"})[0] == "big.png"  # numeric matcher first
    assert b.resolve({"state": "on"})[0] == "on.png"     # falls through


def test_matcher_non_numeric_state_skips_numeric_op():
    b = parse_bind({
        "entity": "x",
        "matchers": [{"gt": 50, "icon": "high.png"}],
        "states": {"on": {"icon": "on.png"}},
        "default": {"icon": "?.png"},
    })
    assert b.resolve({"state": "on"})[0] == "on.png"


def test_parse_matchers_skips_bad_regex():
    out = parse_matchers([{"regex": "[unclosed", "icon": "x.png"}])
    assert out == []


# --- JSON path helper ----------------------------------------------------

def test_get_path_basic():
    data = {"a": {"b": {"c": 42}}}
    assert _get_path(data, "$.a.b.c") == 42
    assert _get_path(data, "a.b.c") == 42


def test_get_path_list_index():
    data = {"items": [{"v": 10}, {"v": 20}]}
    assert _get_path(data, "items.1.v") == 20


def test_get_path_missing_returns_sentinel():
    assert _get_path({"a": 1}, "b") is _MISSING
    assert _get_path({"a": [1, 2]}, "a.5") is _MISSING


def test_get_path_distinguishes_missing_from_null():
    assert _get_path({"a": None}, "a") is None
    assert _get_path({"a": None}, "b") is _MISSING


# --- BindManager dispatch -----------------------------------------------

class _StubKey:
    def __init__(self, position, icon, label, bind):
        self.position, self.icon, self.label, self.bind = position, icon, label, bind


class _StubDial:
    def __init__(self, index, icon, label, bind):
        self.index, self.icon, self.label, self.bind = index, icon, label, bind


class _StubPage:
    def __init__(self, keys=None, dials=None):
        self.keys = keys or []
        self.dials = dials or []


class _StubSource:
    """Minimal generic-WS-shaped source with `on_message`."""
    def __init__(self):
        self._cb = None
    def on_message(self, cb):
        self._cb = cb
    def push(self, raw):
        if self._cb:
            self._cb(raw)


def test_bind_manager_routes_generic_path_to_key_redraw():
    src = _StubSource()
    redraws = []
    bm = BindManager({"hub": src}, redraw_key=lambda *a: redraws.append(a))
    bind = parse_bind({
        "source": "hub", "path": "$.x.state",
        "states": {"on": {"icon": "on.png"}, "off": {"icon": "off.png"}},
    })
    page = _StubPage(keys=[_StubKey((0, 0), "k.png", None, bind)])
    bm.install([page])
    bm.set_active_page(0)

    src.push('{"x": {"state": "on"}}')
    assert redraws == [(0, (0, 0), "on.png", None)]


def test_bind_manager_skips_irrelevant_messages():
    src = _StubSource()
    redraws = []
    bm = BindManager({"hub": src}, redraw_key=lambda *a: redraws.append(a))
    bind = parse_bind({"source": "hub", "path": "$.x", "states": {"on": {"icon": "on.png"}}})
    bm.install([_StubPage(keys=[_StubKey((0, 0), "k.png", None, bind)])])
    bm.set_active_page(0)

    src.push('{"x": "on"}')
    src.push('{"y": "irrelevant"}')   # path missing → no redraw
    src.push('{"x": "on"}')           # same value → no redraw
    assert len(redraws) == 1


def test_bind_manager_routes_dial_to_redraw_dial():
    src = _StubSource()
    keys, dials = [], []
    bm = BindManager(
        {"hub": src},
        redraw_key=lambda *a: keys.append(a),
        redraw_dial=lambda *a: dials.append(a),
    )
    bind = parse_bind({"source": "hub", "path": "$.vol", "text": "Vol {value}"})
    page = _StubPage(dials=[_StubDial(0, "d.png", None, bind)])
    bm.install([page])
    bm.set_active_page(0)

    src.push('{"vol": 42}')
    assert keys == []
    assert dials == [(0, 0, None, "Vol 42")]


def test_bind_transitions_returns_empty_on_first_observation():
    """The very first value (prev=None) must NOT fire on_enter; otherwise
    every reload / reconnect snapshot would re-fire enter actions."""
    b = parse_bind({
        "entity": "light.x",
        "states": {"on": {"on_enter": [{"type": "shell"}]}},
    })
    assert b.transitions(prev=None, new={"state": "on"}) == []


def test_bind_transitions_fires_enter_exit_and_change():
    b = parse_bind({
        "entity": "light.x",
        "states": {
            "on":  {"on_enter": [{"type": "shell", "command": "in"}],
                    "on_exit":  [{"type": "shell", "command": "out_on"}]},
            "off": {"on_enter": [{"type": "shell", "command": "off_in"}]},
        },
        "on_change": [{"type": "shell", "command": "any"}],
    })
    actions = b.transitions(prev={"state": "on"}, new={"state": "off"})
    cmds = [a["command"] for a in actions]
    assert cmds == ["out_on", "off_in", "any"]


def test_bind_transitions_skips_when_unchanged():
    b = parse_bind({
        "entity": "x",
        "states": {"on": {"on_enter": [{"type": "shell"}]}},
    })
    assert b.transitions(prev={"state": "on"}, new={"state": "on"}) == []


def test_bind_manager_fires_transition_actions():
    src = _StubSource()
    fired = []
    bm = BindManager({"hub": src},
                     redraw_key=lambda *a: None,
                     fire=lambda actions: fired.append(actions))
    bind = parse_bind({
        "source": "hub", "path": "$.x",
        "states": {"on":  {"on_enter": [{"type": "shell", "command": "in"}]},
                   "off": {"on_enter": [{"type": "shell", "command": "out"}]}},
    })
    page = _StubPage(keys=[_StubKey((0, 0), "k.png", None, bind)])
    bm.install([page])
    bm.set_active_page(0)

    src.push('{"x": "on"}')   # first observation: no fire (prev=None)
    src.push('{"x": "off"}')  # transition on→off: fire [{"command": "out"}]
    src.push('{"x": "off"}')  # no change: no fire

    assert len(fired) == 1
    assert fired[0][0]["command"] == "out"


def test_bind_resolve_bar_default_0_to_100():
    b = parse_bind({"entity": "x", "bar": True})
    pct, color = b.resolve_bar({"state": "75"})
    assert pct == 0.75
    assert color == "#4ea1ff"


def test_bind_resolve_bar_custom_max():
    b = parse_bind({
        "entity": "light.x",
        "bar": {"attribute": "brightness", "max": 255, "color": "#ffaa00"},
    })
    pct, color = b.resolve_bar({"state": "on", "attributes": {"brightness": 128}})
    assert abs(pct - 128/255) < 0.001
    assert color == "#ffaa00"


def test_bind_resolve_bar_clamps():
    b = parse_bind({"entity": "x", "bar": True})
    over, _ = b.resolve_bar({"state": "150"})
    under, _ = b.resolve_bar({"state": "-20"})
    assert over == 1.0
    assert under == 0.0


def test_bind_resolve_bar_returns_none_for_non_numeric():
    b = parse_bind({"entity": "x", "bar": True})
    pct, _ = b.resolve_bar({"state": "off"})
    assert pct is None


def test_bind_resolve_bar_returns_none_when_not_configured():
    b = parse_bind({"entity": "x"})
    pct, _ = b.resolve_bar({"state": "50"})
    assert pct is None


def test_bind_resolve_extras_returns_tint_and_bg():
    b = parse_bind({
        "entity": "x",
        "states": {"on": {"tint": "#00ff00", "bg_color": "#001100"}},
    })
    extras = b.resolve_extras({"state": "on"})
    assert extras == {"tint": "#00ff00", "bg_color": "#001100"}


def test_bind_resolve_extras_falls_back_to_default():
    b = parse_bind({
        "entity": "x",
        "default": {"tint": "#888888"},
        "states": {"on": {"icon": "on.png"}},  # no extras here
    })
    extras_off = b.resolve_extras({"state": "off"})
    assert extras_off == {"tint": "#888888"}
    extras_on = b.resolve_extras({"state": "on"})
    assert extras_on == {}  # `on` override doesn't have tint


def test_bind_resolve_extras_empty_when_unconfigured():
    b = parse_bind({"entity": "x"})
    assert b.resolve_extras({"state": "on"}) == {}


def test_bind_resolve_bar_per_state_override():
    """A per-state override can carry its own `bar:` block — useful for
    e.g. a light that only shows the brightness bar when it's on."""
    b = parse_bind({
        "entity": "light.x",
        "states": {
            "on":  {"bar": {"attribute": "brightness", "max": 255}},
            "off": {"bar": False},
        },
    })
    on_pct, _ = b.resolve_bar({"state": "on", "attributes": {"brightness": 100}})
    off_pct, _ = b.resolve_bar({"state": "off"})
    assert on_pct is not None
    assert off_pct is None


def test_bind_manager_drops_changes_on_inactive_pages():
    src = _StubSource()
    redraws = []
    bm = BindManager({"hub": src}, redraw_key=lambda *a: redraws.append(a))
    bind = parse_bind({"source": "hub", "path": "$.x", "states": {"on": {"icon": "on.png"}}})
    pages = [
        _StubPage(keys=[_StubKey((0, 0), "p0.png", None, bind)]),
        _StubPage(keys=[_StubKey((0, 0), "p1.png", None, bind)]),
    ]
    bm.install(pages)
    bm.set_active_page(1)  # only page 1 is rendered

    src.push('{"x": "on"}')
    # Both pages are subscribed but only page 1 redraws
    assert len(redraws) == 1
    assert redraws[0][0] == 1
