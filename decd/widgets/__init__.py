"""Widget registry: time-/HTTP-/poll-driven 120×120 key tiles.

A widget is a function that returns a JPEG byte string. Widgets own the
entire key surface — they do not get composed with `compose_key` and
ignore the key's static `icon` / `label`. Use them when the key shows
data that updates on a timer (clock, weather, exchange rate) rather than
on a source event.

Register with `@register_widget("name")`. The daemon's `WidgetScheduler`
reruns the function on each refresh tick and uploads the result.
"""

from __future__ import annotations

import logging
from typing import Any, Callable

log = logging.getLogger("decd.widgets")

WidgetFn = Callable[..., bytes]
_WIDGETS: dict[str, WidgetFn] = {}


def register_widget(name: str) -> Callable[[WidgetFn], WidgetFn]:
    def deco(fn: WidgetFn) -> WidgetFn:
        _WIDGETS[name] = fn
        return fn
    return deco


def render_widget(name: str, params: dict[str, Any]) -> bytes:
    fn = _WIDGETS.get(name)
    if fn is None:
        raise ValueError(f"unknown widget: {name!r}")
    return fn(**params)


def registered_widgets() -> list[str]:
    return sorted(_WIDGETS)


# Import widget modules so their decorators run.
from decd.widgets import clock, kwin, system, weather  # noqa: E402,F401
