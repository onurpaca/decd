"""System widgets: CPU usage, RAM usage, battery state.

These read /proc and /sys directly — no extra deps. CPU + network deltas
keep a per-widget previous-snapshot in module state so successive ticks
report rate-of-change rather than raw counters.
"""

from __future__ import annotations

import logging
import time
from io import BytesIO
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

from decd.widgets import register_widget

log = logging.getLogger("decd.widgets.system")

KEY_SIZE = 120
_ASSETS = Path(__file__).resolve().parent.parent / "assets" / "icons" / "widgets"
_FONT_CHAIN = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/dejavu-sans-fonts/DejaVuSans.ttf",
    "/usr/share/fonts/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/google-noto/NotoSans-Regular.ttf",
    "/usr/share/fonts/open-sans/OpenSans-Regular.ttf",
    "/usr/share/fonts/google-droid-sans-fonts/DroidSans.ttf",
)
_FONT_BOLD_CHAIN = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/dejavu-sans-fonts/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/google-noto/NotoSans-Bold.ttf",
    "/usr/share/fonts/open-sans/OpenSans-Bold.ttf",
)


def _font(size: int, bold: bool = False) -> ImageFont.ImageFont:
    chain = _FONT_BOLD_CHAIN if bold else _FONT_CHAIN
    for p in chain:
        try:
            return ImageFont.truetype(p, size)
        except OSError:
            continue
    # Fall through to non-bold if bold isn't available
    if bold:
        return _font(size, bold=False)
    return ImageFont.load_default()


def _paste_icon(canvas: Image.Image, icon_path: Path, target_h: int,
                center_y: int) -> None:
    """Composite an RGBA icon onto the (RGB) canvas at vertical center
    `center_y`, scaled to `target_h` height while preserving aspect."""
    if not icon_path.exists():
        return
    icon = Image.open(icon_path).convert("RGBA")
    # Composite onto a black RGBA backplate so we don't pull RGB from
    # transparent pixels when we drop alpha later.
    bg = Image.new("RGBA", icon.size, (0, 0, 0, 0))
    bg.alpha_composite(icon)
    # Scale by height
    ratio = target_h / icon.height
    new_w = int(icon.width * ratio)
    bg = bg.resize((new_w, target_h), Image.LANCZOS)
    x = (KEY_SIZE - new_w) // 2
    y = center_y - target_h // 2
    canvas.paste(bg, (x, y), bg)


def _render_tile(value: str, *, icon: str | None = None,
                 pct: float | None = None,
                 bar_color: str = "#4ea1ff",
                 value_color: str = "#ffffff",
                 value_size_max: int = 60) -> bytes:
    """Unified 120x120 widget tile.

    Layout (consistent across clock / date / cpu / memory):
      - value text at the top half, bold, white, auto-fit (max 60px)
      - decorative icon at the bottom half (~38px tall)
      - optional thin bar overlay at the very bottom for percentage metrics

    The shared template is what makes a row of mixed widget tiles read
    as a single coherent strip on the deck."""
    canvas = Image.new("RGB", (KEY_SIZE, KEY_SIZE), "#000000")
    draw = ImageDraw.Draw(canvas)

    # --- value -----------------------------------------------------------
    # When no icon is supplied (and no bar), the value gets the full tile
    # and is vertically centered. With an icon below it, the value sits
    # in the top half so the icon has its own band.
    if icon:
        value_band = (4, 4, KEY_SIZE - 4, 60)
    elif pct is not None:
        value_band = (4, 4, KEY_SIZE - 4, KEY_SIZE - 14)
    else:
        value_band = (4, 4, KEY_SIZE - 4, KEY_SIZE - 4)
    band_w = value_band[2] - value_band[0]
    band_h = value_band[3] - value_band[1]
    size = value_size_max
    while size >= 18:
        f = _font(size, bold=True)
        bb = draw.textbbox((0, 0), value, font=f)
        if bb[2] - bb[0] <= band_w and bb[3] - bb[1] <= band_h:
            break
        size -= 2
    f = _font(size, bold=True)
    bb = draw.textbbox((0, 0), value, font=f)
    vw, vh = bb[2] - bb[0], bb[3] - bb[1]
    vx = value_band[0] + (band_w - vw) // 2
    vy = value_band[1] + (band_h - vh) // 2 - 2
    draw.text((vx, vy), value, font=f, fill=value_color)

    # --- icon (bottom half) --------------------------------------------
    if icon:
        icon_path = _ASSETS / icon
        # Leave a sliver at the bottom for the bar when present
        icon_band_top = 64
        icon_band_bot = (KEY_SIZE - 14) if pct is not None else KEY_SIZE - 4
        target_h = min(38, icon_band_bot - icon_band_top - 2)
        center_y = (icon_band_top + icon_band_bot) // 2
        _paste_icon(canvas, icon_path, target_h, center_y)

    # --- optional bar (bottom 8px) -------------------------------------
    if pct is not None:
        pct = max(0.0, min(1.0, pct))
        bar_y = KEY_SIZE - 10
        bar_h = 6
        track = (8, bar_y, KEY_SIZE - 8, bar_y + bar_h)
        draw.rectangle(track, fill="#1a1a1a", outline="#3a3a3a")
        if pct > 0:
            fill_w = int((track[2] - track[0]) * pct)
            if fill_w >= 2:
                draw.rectangle(
                    (track[0] + 1, track[1] + 1, track[0] + fill_w, track[3] - 1),
                    fill=bar_color,
                )

    buf = BytesIO()
    canvas.save(buf, format="JPEG", quality=85)
    return buf.getvalue()


def _render_metric(label: str, value: str, pct: float | None,
                   bar_color: str = "#4ea1ff", icon: str | None = None,
                   value_size_max: int = 60) -> bytes:
    """Backward-compat wrapper around `_render_tile`."""
    del label
    return _render_tile(value, icon=icon, pct=pct, bar_color=bar_color,
                        value_size_max=value_size_max)


# --- CPU ---------------------------------------------------------------

# Module-level previous snapshot for CPU delta computation.
_CPU_PREV: tuple[int, int] | None = None


def _read_cpu_total_idle() -> tuple[int, int] | None:
    try:
        with open("/proc/stat") as f:
            line = f.readline()
    except OSError:
        return None
    parts = line.split()
    if not parts or parts[0] != "cpu":
        return None
    try:
        nums = [int(x) for x in parts[1:]]
    except ValueError:
        return None
    # /proc/stat fields: user, nice, system, idle, iowait, irq, softirq, steal, ...
    idle = nums[3] + (nums[4] if len(nums) > 4 else 0)
    total = sum(nums)
    return total, idle


@register_widget("cpu")
def render_cpu(label: str = "CPU", color: str = "#4ea1ff", **_: object) -> bytes:
    global _CPU_PREV
    snap = _read_cpu_total_idle()
    if snap is None:
        return _render_metric(label, "?", None, color, icon="cpu.png", value_size_max=44)
    prev = _CPU_PREV
    _CPU_PREV = snap
    if prev is None:
        return _render_metric(label, "0%", 0.0, color, icon="cpu.png", value_size_max=44)
    total_delta = snap[0] - prev[0]
    idle_delta = snap[1] - prev[1]
    if total_delta <= 0:
        return _render_metric(label, "0%", 0.0, color, icon="cpu.png", value_size_max=44)
    used = (total_delta - idle_delta) / total_delta
    return _render_metric(label, f"{int(used * 100)}%", used, color,
                          icon="cpu.png", value_size_max=44)


# --- Memory ------------------------------------------------------------

@register_widget("memory")
def render_memory(label: str = "RAM", color: str = "#4ea1ff", **_: object) -> bytes:
    try:
        with open("/proc/meminfo") as f:
            lines = f.readlines()
    except OSError:
        return _render_metric(label, "?", None, color, icon="memory.png")
    info: dict[str, int] = {}
    for line in lines:
        key, _, rest = line.partition(":")
        try:
            info[key.strip()] = int(rest.strip().split()[0])
        except (IndexError, ValueError):
            continue
    total = info.get("MemTotal")
    avail = info.get("MemAvailable", info.get("MemFree"))
    if not total or avail is None:
        return _render_metric(label, "?", None, color, icon="memory.png")
    used_pct = 1.0 - (avail / total)
    used_gb = (total - avail) / 1024 / 1024
    return _render_metric(label, f"{used_gb:.1f}G", used_pct, color, icon="memory.png")


# --- Battery -----------------------------------------------------------

def _find_battery() -> Path | None:
    base = Path("/sys/class/power_supply")
    if not base.exists():
        return None
    for d in sorted(base.iterdir()):
        try:
            type_ = (d / "type").read_text().strip()
        except OSError:
            continue
        if type_ == "Battery":
            return d
    return None


@register_widget("battery")
def render_battery(label: str = "Bat", **_: object) -> bytes:
    bat = _find_battery()
    if bat is None:
        return _render_metric(label, "—", None)
    try:
        capacity = int((bat / "capacity").read_text().strip())
    except (OSError, ValueError):
        return _render_metric(label, "?", None)
    try:
        status = (bat / "status").read_text().strip()
    except OSError:
        status = "Unknown"
    pct = capacity / 100.0
    # Color the bar: red < 20%, yellow < 50%, green >= 50%; cyan when charging.
    if status == "Charging":
        color = "#4eb1ff"
    elif capacity < 20:
        color = "#ff5555"
    elif capacity < 50:
        color = "#ffcc55"
    else:
        color = "#55cc66"
    suffix = "+" if status == "Charging" else ""
    return _render_metric(label, f"{capacity}%{suffix}", pct, color)
