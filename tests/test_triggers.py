"""Tests for decd.triggers."""

from __future__ import annotations

from decd.triggers import (
    Condition,
    Trigger,
    TriggerManager,
    _parse_condition,
    parse_trigger,
    parse_triggers,
)


def test_parse_trigger_minimal():
    t = parse_trigger({"source": "ha", "event": "x"})
    assert t is not None and t.source == "ha" and t.event == "x"


def test_parse_trigger_rejects_incomplete():
    assert parse_trigger({"event": "x"}) is None
    assert parse_trigger({"source": "ha"}) is None
    assert parse_trigger("nope") is None


def test_parse_triggers_filters_invalid():
    out = parse_triggers([
        {"source": "ha", "event": "x"},
        {"event": "missing_source"},
        {"source": "ha", "event": "y", "actions": [{"type": "shell"}]},
    ])
    assert len(out) == 2
    assert {t.event for t in out} == {"x", "y"}


class _StubHA:
    """Source stub exposing on_event(); records subscriptions and lets the
    test push synthetic events in."""
    def __init__(self):
        self.handlers: dict = {}
    def on_event(self, etype, cb):
        self.handlers.setdefault(etype, []).append(cb)
    def push(self, etype, data):
        for cb in self.handlers.get(etype, []):
            cb({"event_type": etype, "data": data})


def test_trigger_fires_actions_on_event():
    src = _StubHA()
    fired = []
    tm = TriggerManager({"ha": src}, fire=lambda actions: fired.append(actions))
    tm.install([Trigger(source="ha", event="ping",
                        actions=[{"type": "noop"}])])
    src.push("ping", {})
    assert fired == [[{"type": "noop"}]]


def test_trigger_when_filter_blocks_non_matching():
    src = _StubHA()
    fired = []
    tm = TriggerManager({"ha": src}, fire=lambda actions: fired.append(actions))
    tm.install([Trigger(source="ha", event="ping",
                        when={"id": "doorbell"},
                        actions=[{"type": "noop"}])])
    src.push("ping", {"id": "elsewhere"})
    src.push("ping", {"id": "doorbell"})
    assert len(fired) == 1


def test_trigger_when_filter_string_compare_ints():
    """`when:` allows YAML integer values to match string event data."""
    src = _StubHA()
    fired = []
    tm = TriggerManager({"ha": src}, fire=lambda actions: fired.append(actions))
    tm.install([Trigger(source="ha", event="x", when={"n": 5},
                        actions=[{"type": "noop"}])])
    src.push("x", {"n": "5"})
    assert len(fired) == 1


def test_trigger_skips_unknown_source():
    src = _StubHA()
    fired = []
    tm = TriggerManager({"ha": src}, fire=lambda actions: fired.append(actions))
    tm.install([Trigger(source="ghost", event="x", actions=[{"type": "noop"}])])
    # No subscription should have happened
    assert src.handlers == {}


# --- generic WS triggers --------------------------------------------------

class _StubWS:
    """Source stub exposing on_message; lets the test push synthetic
    messages so we don't need a real WebSocket."""
    def __init__(self):
        self.handlers: list = []
    def on_message(self, cb):
        self.handlers.append(cb)
    def push(self, raw):
        for cb in self.handlers:
            cb(raw)


def test_parse_condition_basic():
    c = _parse_condition({"path": "$.severity", "gte": 3})
    assert c is not None and c.op == "gte" and c.value == 3


def test_parse_condition_rejects_missing_path():
    assert _parse_condition({"equals": 1}) is None


def test_parse_trigger_generic_ws_form():
    t = parse_trigger({
        "source": "hub",
        "match": [{"path": "$.t", "equals": "alarm"}],
        "actions": [{"type": "shell"}],
    })
    assert t is not None
    assert t.event == ""
    assert len(t.match) == 1


def test_parse_trigger_rejects_neither_event_nor_match():
    assert parse_trigger({"source": "hub"}) is None


def test_generic_ws_trigger_fires_on_match():
    src = _StubWS()
    fired = []
    tm = TriggerManager({"hub": src}, fire=lambda a: fired.append(a))
    tm.install([Trigger(
        source="hub",
        match=[Condition(path="$.event_type", op="equals", value="alarm")],
        actions=[{"type": "noop"}],
    )])
    src.push('{"event_type": "alarm", "id": 1}')
    assert len(fired) == 1


def test_generic_ws_trigger_skips_non_match():
    src = _StubWS()
    fired = []
    tm = TriggerManager({"hub": src}, fire=lambda a: fired.append(a))
    tm.install([Trigger(
        source="hub",
        match=[Condition(path="$.event_type", op="equals", value="alarm")],
        actions=[{"type": "noop"}],
    )])
    src.push('{"event_type": "info"}')
    src.push('{"unrelated": true}')
    assert fired == []


def test_generic_ws_trigger_multiple_conditions_and():
    src = _StubWS()
    fired = []
    tm = TriggerManager({"hub": src}, fire=lambda a: fired.append(a))
    tm.install([Trigger(
        source="hub",
        match=[
            Condition(path="$.type", op="equals", value="alarm"),
            Condition(path="$.severity", op="gte", value=3),
        ],
        actions=[{"type": "noop"}],
    )])
    src.push('{"type": "alarm", "severity": 2}')   # first OK, second fails
    src.push('{"type": "info", "severity": 5}')    # second OK, first fails
    src.push('{"type": "alarm", "severity": 5}')   # both pass
    assert len(fired) == 1


def test_generic_ws_trigger_ignores_non_json():
    src = _StubWS()
    fired = []
    tm = TriggerManager({"hub": src}, fire=lambda a: fired.append(a))
    tm.install([Trigger(
        source="hub",
        match=[Condition(path="$.x", op="equals", value=1)],
        actions=[{"type": "noop"}],
    )])
    src.push("not-json")
    src.push("")
    assert fired == []
