"""Tests for the widget registry + bundled widgets."""

from __future__ import annotations

from io import BytesIO

import pytest
from PIL import Image

from decd.widgets import register_widget, registered_widgets, render_widget


def test_clock_and_weather_registered():
    names = registered_widgets()
    assert "clock" in names
    assert "weather" in names


def test_render_clock_returns_120x120_jpeg():
    out = render_widget("clock", {"format": "%H:%M"})
    img = Image.open(BytesIO(out))
    assert img.size == (120, 120)


def test_render_widget_unknown_raises():
    with pytest.raises(ValueError):
        render_widget("not_a_real_widget", {})


def test_render_widget_ignores_extra_params():
    """Widgets accept **_ so config can carry decd-specific keys (`type`,
    `refresh`) without them leaking into the renderer signature."""
    out = render_widget("clock", {"format": "%H:%M", "extra": "ignored"})
    assert isinstance(out, bytes)


def test_register_widget_decorator_registers():
    @register_widget("__test_widget__")
    def fake(**_):
        return b""
    assert "__test_widget__" in registered_widgets()


# --- system widgets ------------------------------------------------------

def test_system_widgets_registered():
    names = registered_widgets()
    assert "cpu" in names
    assert "memory" in names
    assert "battery" in names


def test_render_cpu_returns_120x120_jpeg():
    # Two calls — first establishes baseline, second computes delta.
    render_widget("cpu", {})
    out = render_widget("cpu", {})
    img = Image.open(BytesIO(out))
    assert img.size == (120, 120)


def test_render_memory_returns_120x120_jpeg():
    out = render_widget("memory", {})
    img = Image.open(BytesIO(out))
    assert img.size == (120, 120)


def test_render_battery_returns_120x120_jpeg():
    out = render_widget("battery", {})
    img = Image.open(BytesIO(out))
    assert img.size == (120, 120)
