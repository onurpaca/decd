"""Pillow-based icon/label composer — supports animated GIF/APNG/WebP."""

from __future__ import annotations

import os
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFont, ImageSequence


KEY_SIZE = 120


@dataclass
class KeyFrames:
    """Rendered frames for a key. For static icons this holds a single frame
    with delay_ms=0. For animated icons, each entry carries its GIF-frame delay."""
    frames: list[tuple[bytes, int]]

    @property
    def is_animated(self) -> bool:
        return len(self.frames) > 1

    @property
    def first(self) -> bytes:
        return self.frames[0][0]


_DEFAULT_FONTS = (
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/dejavu-sans-fonts/DejaVuSans.ttf",
    "/usr/share/fonts/dejavu/DejaVuSans.ttf",
    "/usr/share/fonts/google-noto/NotoSans-Regular.ttf",
    "/usr/share/fonts/open-sans/OpenSans-Regular.ttf",
    "/usr/share/fonts/google-droid-sans-fonts/DroidSans.ttf",
)


def _load_font(size: int) -> ImageFont.ImageFont:
    """Load the rendering font.

    Override priority: `DECD_FONT` env var (absolute path) → built-in
    DejaVu chain → Pillow's bitmap default. Cached per (path, size) by
    Pillow internally.
    """
    custom = os.environ.get("DECD_FONT")
    if custom:
        try:
            return ImageFont.truetype(custom, size)
        except OSError:
            pass
    for path in _DEFAULT_FONTS:
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            continue
    return ImageFont.load_default()


def _wrap_label(label: str, font: ImageFont.ImageFont,
                draw: ImageDraw.ImageDraw, max_width: int) -> list[str]:
    """Word-wrap `label` to fit `max_width`. Honours embedded `\\n`."""
    out: list[str] = []
    for raw in label.split("\n"):
        words = raw.split(" ")
        line = ""
        for w in words:
            candidate = w if not line else line + " " + w
            bbox = draw.textbbox((0, 0), candidate, font=font)
            if bbox[2] - bbox[0] <= max_width or not line:
                line = candidate
            else:
                out.append(line)
                line = w
        if line:
            out.append(line)
    return out or [""]


def _hex_to_rgb(s: str) -> tuple[int, int, int]:
    s = s.lstrip("#")
    if len(s) == 3:
        s = "".join(ch * 2 for ch in s)
    return (int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16))


def _apply_tint(icon: Image.Image, tint: str, strength: float = 0.5) -> Image.Image:
    """Multiply-blend the icon with a solid color so the icon picks up
    the tint while keeping its shape and detail."""
    icon_rgb = icon.convert("RGB")
    color = Image.new("RGB", icon_rgb.size, _hex_to_rgb(tint))
    multiplied = ImageChops.multiply(icon_rgb, color)
    if strength >= 1.0:
        return multiplied
    return Image.blend(icon_rgb, multiplied, strength)


def _compose_single(
    icon: Image.Image | None,
    label: str | None,
    label_color: str,
    bar_pct: float | None = None,
    bar_color: str = "#4ea1ff",
    bg_color: str = "#000000",
    tint: str | None = None,
    label_position: str = "bottom",
) -> bytes:
    """Render one 120x120 RGB JPEG from a PIL image (optional), label, and
    optional progress bar (`bar_pct`: 0.0–1.0).

    `label_position`:
      - "bottom" (default): caption under the icon
      - "center": label drawn centered over the icon (HA-light style),
        with a heavier shadow for legibility against the artwork
    """
    canvas = Image.new("RGB", (KEY_SIZE, KEY_SIZE), bg_color)

    if icon is not None:
        # Composite RGBA onto a same-color background BEFORE downsizing,
        # otherwise transparent pixels keep whatever RGB they happened to
        # carry (often near-black) and produce visible bands/stripes when
        # the icon is alpha-feathered around the edges.
        rgba = icon.convert("RGBA")
        bg = Image.new("RGBA", rgba.size, bg_color)
        bg.alpha_composite(rgba)
        rgb = bg.convert("RGB")
        rgb.thumbnail((KEY_SIZE, KEY_SIZE), Image.LANCZOS)
        if tint:
            rgb = _apply_tint(rgb, tint)
        x = (KEY_SIZE - rgb.width) // 2
        y = (KEY_SIZE - rgb.height) // 2
        canvas.paste(rgb, (x, y))

    draw = ImageDraw.Draw(canvas)

    if bar_pct is not None:
        # Track + fill at the bottom of the tile, above where the label
        # would sit. 6px tall, 8px from each side.
        pct = max(0.0, min(1.0, float(bar_pct)))
        bar_y = KEY_SIZE - (28 if label else 14)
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

    if label:
        # Auto-fit:
        #   - no icon: 48px (drops to 32px if it wraps), centered vertically
        #   - icon, label_position="center": 22px overlaid on icon, both centered
        #   - icon, label_position="bottom": 16px caption under icon
        center_overlay = icon is not None and label_position == "center"
        if icon is None:
            font = _load_font(48)
            lines = _wrap_label(label, font, draw, max_width=KEY_SIZE - 8)
            if len(lines) > 1:
                font = _load_font(32)
                lines = _wrap_label(label, font, draw, max_width=KEY_SIZE - 8)
        elif center_overlay:
            font = _load_font(22)
            lines = _wrap_label(label, font, draw, max_width=KEY_SIZE - 8)
        else:
            font = _load_font(16)
            lines = _wrap_label(label, font, draw, max_width=KEY_SIZE - 8)

        line_h = font.getbbox("Ag")[3] - font.getbbox("Ag")[1]
        block_h = line_h * len(lines) + 2 * (len(lines) - 1)

        if icon is None:
            ty_start = (KEY_SIZE - block_h) // 2 - 2
            if bar_pct is not None:
                ty_start -= 6
        elif center_overlay:
            # Vertically centered on the tile, sitting on top of the icon.
            # Lifted a touch when a progress bar eats the bottom strip.
            ty_start = (KEY_SIZE - block_h) // 2 - 2
            if bar_pct is not None:
                ty_start -= 6
        else:
            ty_start = KEY_SIZE - block_h - 4
            if bar_pct is not None:
                ty_start -= 12

        for i, line in enumerate(lines):
            bbox = draw.textbbox((0, 0), line, font=font)
            tw = bbox[2] - bbox[0]
            tx = (KEY_SIZE - tw) // 2
            ty = ty_start + i * (line_h + 2)
            if center_overlay:
                # 8-direction shadow halo so the label stays legible over
                # whatever icon artwork sits underneath.
                for dx, dy in ((-1, 0), (1, 0), (0, -1), (0, 1),
                               (-1, -1), (1, -1), (-1, 1), (1, 1)):
                    draw.text((tx + dx, ty + dy), line, font=font, fill="#000000")
            else:
                draw.text((tx + 1, ty + 1), line, font=font, fill="#000000")
            draw.text((tx, ty), line, font=font, fill=label_color)

    buf = BytesIO()
    canvas.save(buf, format="JPEG", quality=85)
    return buf.getvalue()


def _is_animated(img: Image.Image) -> bool:
    if getattr(img, "is_animated", False):
        return True
    try:
        return img.n_frames > 1
    except Exception:
        return False


def compose_key(
    icon_path: str | Path | None,
    label: str | None = None,
    label_color: str = "#ffffff",
    bar_pct: float | None = None,
    bar_color: str = "#4ea1ff",
    bg_color: str = "#000000",
    tint: str | None = None,
    label_position: str = "bottom",
) -> KeyFrames:
    """Compose a key image — returns KeyFrames (1 frame for static, N for
    animated). When `bar_pct` is given, a progress bar is overlaid; in
    that case animation is dropped (the bar moves on state, not on time)."""
    if bar_pct is not None or tint is not None or bg_color != "#000000":
        # Any of bar/tint/bg force a static render; animated icons collapse
        # to first frame. Cache wins are minor and the JPEG is fresh anyway.
        if icon_path is None:
            base = _compose_single(None, label, label_color,
                                    bar_pct, bar_color, bg_color, tint,
                                    label_position=label_position)
            return KeyFrames(frames=[(base, 0)])
        icon = Image.open(icon_path)
        return KeyFrames(frames=[(_compose_single(
            icon, label, label_color, bar_pct, bar_color, bg_color, tint,
            label_position=label_position), 0)])

    if icon_path is None:
        return KeyFrames(frames=[(_compose_single(
            None, label, label_color, label_position=label_position), 0)])

    icon = Image.open(icon_path)

    if not _is_animated(icon):
        return KeyFrames(frames=[(_compose_single(
            icon, label, label_color, label_position=label_position), 0)])

    frames: list[tuple[bytes, int]] = []
    for frame in ImageSequence.Iterator(icon):
        # Copy so that seeking in the iterator doesn't mutate the composed frame.
        rgb = frame.convert("RGBA")
        jpeg = _compose_single(rgb, label, label_color, label_position=label_position)
        delay = int(frame.info.get("duration") or 100)
        if delay < 20:  # sanity floor — some GIFs report 0ms, which would busy-loop
            delay = 20
        frames.append((jpeg, delay))

    if not frames:
        # Pillow failed to iterate — fall back to first frame static.
        return KeyFrames(frames=[(_compose_single(
            icon, label, label_color, label_position=label_position), 0)])

    return KeyFrames(frames=frames)


def compose_icon(
    icon_path: str | Path | None,
    label: str | None = None,
    label_color: str = "#ffffff",
) -> bytes:
    """Backward-compat: returns the first frame only (ignores animation)."""
    return compose_key(icon_path, label=label, label_color=label_color).first


def jpeg_chunked(data: bytes, chunk_size: int = 1024) -> list[bytes]:
    return [data[i : i + chunk_size] for i in range(0, len(data), chunk_size)]


# --- touchscreen composition --------------------------------------------

TOUCH_WIDTH = 800
TOUCH_HEIGHT = 100


ZONE_WIDTH = 200
ZONE_HEIGHT = TOUCH_HEIGHT


def _wallpaper_canvas(wallpaper_path: str | Path | None,
                      width: int, height: int,
                      crop_x: int = 0) -> Image.Image:
    """Build the touchscreen background, resized to the strip's full size,
    then optionally cropped to a sub-region for partial uploads."""
    if wallpaper_path is not None:
        full = Image.open(wallpaper_path).convert("RGB").resize(
            (TOUCH_WIDTH, TOUCH_HEIGHT)
        )
        if (width, height) == (TOUCH_WIDTH, TOUCH_HEIGHT) and crop_x == 0:
            return full
        return full.crop((crop_x, 0, crop_x + width, height))
    return Image.new("RGB", (width, height), "#000000")


def compose_touchscreen_zone(
    wallpaper_path: str | Path | None,
    dial_index: int,
    num_dials: int,
    icon_path: Path | None,
    label: str | None,
    label_color: str = "#ffffff",
) -> bytes:
    """Render a single 200x100 dial zone as a JPEG, suitable for partial
    touchscreen upload via `touchscreen_image_reports(x, 0, 200, 100, ...)`."""
    seg_w = TOUCH_WIDTH // max(num_dials, 1) if num_dials else TOUCH_WIDTH
    crop_x = dial_index * seg_w
    canvas = _wallpaper_canvas(wallpaper_path, seg_w, TOUCH_HEIGHT, crop_x=crop_x)
    draw = ImageDraw.Draw(canvas)
    font = _load_font(14)
    icon_size = 72

    cx = seg_w // 2
    if icon_path is not None and Path(icon_path).exists():
        icon = Image.open(icon_path).convert("RGBA")
        icon.thumbnail((icon_size, icon_size), Image.LANCZOS)
        ix = cx - icon.width // 2
        iy = (TOUCH_HEIGHT - icon.height) // 2 - (8 if label else 0)
        canvas.paste(icon, (ix, iy), icon if icon.mode == "RGBA" else None)

    if label:
        bbox = draw.textbbox((0, 0), label, font=font)
        tw = bbox[2] - bbox[0]
        th = bbox[3] - bbox[1]
        tx = cx - tw // 2
        ty = TOUCH_HEIGHT - th - 6
        draw.text((tx + 1, ty + 1), label, font=font, fill="#000000")
        draw.text((tx, ty), label, font=font, fill=label_color)

    buf = BytesIO()
    canvas.save(buf, format="JPEG", quality=85)
    return buf.getvalue()


def compose_touchscreen(
    wallpaper_path: str | Path | None,
    dials: list[tuple[Path | None, str | None]],
    label_color: str = "#ffffff",
) -> bytes:
    """Compose the 800x100 touchscreen image for a page.

    `dials` is a list of (icon_path, label) tuples in dial-index order. Each
    dial occupies a 200x100 segment of the touchscreen.
    """
    if wallpaper_path is not None:
        canvas = (
            Image.open(wallpaper_path)
            .convert("RGB")
            .resize((TOUCH_WIDTH, TOUCH_HEIGHT))
        )
    else:
        canvas = Image.new("RGB", (TOUCH_WIDTH, TOUCH_HEIGHT), "#000000")

    draw = ImageDraw.Draw(canvas)
    font = _load_font(14)

    seg_w = TOUCH_WIDTH // max(len(dials), 1) if dials else TOUCH_WIDTH
    icon_size = 72

    for i, (icon_path, label) in enumerate(dials):
        cx = i * seg_w + seg_w // 2
        if icon_path is not None and Path(icon_path).exists():
            icon = Image.open(icon_path).convert("RGBA")
            icon.thumbnail((icon_size, icon_size), Image.LANCZOS)
            ix = cx - icon.width // 2
            iy = (TOUCH_HEIGHT - icon.height) // 2 - (8 if label else 0)
            canvas.paste(icon, (ix, iy), icon if icon.mode == "RGBA" else None)

        if label:
            bbox = draw.textbbox((0, 0), label, font=font)
            tw = bbox[2] - bbox[0]
            th = bbox[3] - bbox[1]
            tx = cx - tw // 2
            ty = TOUCH_HEIGHT - th - 6
            draw.text((tx + 1, ty + 1), label, font=font, fill="#000000")
            draw.text((tx, ty), label, font=font, fill=label_color)

    buf = BytesIO()
    canvas.save(buf, format="JPEG", quality=85)
    return buf.getvalue()
