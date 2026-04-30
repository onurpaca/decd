"""Tests for decd.renderer (image composition)."""

from __future__ import annotations

from io import BytesIO

import pytest
from PIL import Image

from decd.renderer import (
    KeyFrames,
    compose_key,
    compose_touchscreen,
    compose_touchscreen_zone,
)


def _open_jpeg(b: bytes) -> Image.Image:
    return Image.open(BytesIO(b))


def test_compose_key_static_label_only():
    kf = compose_key(None, label="Hi")
    assert isinstance(kf, KeyFrames)
    assert not kf.is_animated
    img = _open_jpeg(kf.first)
    assert img.size == (120, 120)


def test_compose_key_no_icon_no_label():
    kf = compose_key(None, label=None)
    img = _open_jpeg(kf.first)
    assert img.size == (120, 120)


def test_compose_touchscreen_size():
    out = compose_touchscreen(None, [(None, "A"), (None, "B"), (None, "C"), (None, "D")])
    img = _open_jpeg(out)
    assert img.size == (800, 100)


def test_compose_touchscreen_zone_size():
    out = compose_touchscreen_zone(None, dial_index=0, num_dials=4,
                                    icon_path=None, label="Vol 42")
    img = _open_jpeg(out)
    assert img.size == (200, 100)


def test_zone_smaller_than_full_strip():
    """Sanity: the partial zone JPEG is smaller than a full strip with the
    same content — that's the whole point of zone redraws."""
    full = compose_touchscreen(None, [(None, "x"), (None, "y"), (None, "z"), (None, "w")])
    zone = compose_touchscreen_zone(None, 0, 4, None, "x")
    assert len(zone) < len(full)


def test_zone_index_does_not_crash_for_3():
    """Last zone (right edge) — exercises bounds in the wallpaper crop path."""
    out = compose_touchscreen_zone(None, dial_index=3, num_dials=4,
                                    icon_path=None, label="last")
    img = _open_jpeg(out)
    assert img.size == (200, 100)


def test_compose_key_with_bar_returns_static_frame():
    """Bar overlay forces a single static frame even with otherwise
    animation-supporting paths."""
    kf = compose_key(None, label="50%", bar_pct=0.5)
    assert not kf.is_animated
    img = _open_jpeg(kf.first)
    assert img.size == (120, 120)


def test_compose_key_bar_pct_clamps():
    """compose_key clamps internally; it should accept out-of-range
    values without raising."""
    kf = compose_key(None, label=None, bar_pct=2.0)
    assert isinstance(kf, KeyFrames)
    kf2 = compose_key(None, label=None, bar_pct=-0.5)
    assert isinstance(kf2, KeyFrames)


def test_compose_key_with_tint():
    """A tint param produces a static frame; doesn't crash, output JPEG."""
    kf = compose_key(None, label="X", tint="#ff0000")
    assert not kf.is_animated
    img = _open_jpeg(kf.first)
    assert img.size == (120, 120)


def test_compose_key_with_bg_color():
    kf = compose_key(None, label="bg", bg_color="#003355")
    img = _open_jpeg(kf.first)
    assert img.size == (120, 120)
    # First-pixel sanity: top-left should be (close to) the bg color
    px = img.getpixel((0, 0))
    assert px[0] < 50 and px[1] < 100 and px[2] > 50  # roughly dark blue


def test_multi_line_label_via_newline():
    kf = compose_key(None, label="one\ntwo\nthree")
    img = _open_jpeg(kf.first)
    assert img.size == (120, 120)


def test_long_label_wraps_without_overflow():
    """Word-wrap: a long string with spaces should fit in 120px width."""
    long_label = "this is a very long label that should wrap"
    kf = compose_key(None, label=long_label)
    img = _open_jpeg(kf.first)
    assert img.size == (120, 120)


def test_custom_font_env_var(monkeypatch):
    """Setting DECD_FONT to a non-existent path falls through to defaults
    rather than raising."""
    monkeypatch.setenv("DECD_FONT", "/nonexistent/font.ttf")
    kf = compose_key(None, label="test")
    img = _open_jpeg(kf.first)
    assert img.size == (120, 120)
