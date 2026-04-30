"""Weather widget."""

import urllib.request
from io import BytesIO
from typing import Any

from PIL import Image, ImageDraw, ImageFont

from decd.widgets import register_widget


@register_widget("weather")
def render_weather(
    url: str | None = None,
    api_key: str | None = None,
    city: str = "",
    unit: str = "c",
    **_: object,
) -> bytes:
    """Fetch weather and render 120x120 JPEG."""
    img = Image.new("RGB", (120, 120), "#000000")
    draw = ImageDraw.Draw(img)

    try:
        font = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 16)
    except OSError:
        font = ImageFont.load_default()

    if url and api_key:
        try:
            data = _fetch_weather(url, api_key, city, unit)
            draw.text((10, 10), data["temp"], font=font, fill="#ffffff")
            draw.text((10, 35), data["condition"], font=font, fill="#aaaaaa")
        except Exception:
            draw.text((10, 50), "Weather error", font=font, fill="#ff0000")
    else:
        draw.text((10, 50), "No weather config", font=font, fill="#666666")

    buf = BytesIO()
    img.save(buf, format="JPEG", quality=85)
    return buf.getvalue()


def _fetch_weather(url: str, api_key: str, city: str, unit: str) -> dict[str, Any]:
    req = urllib.request.Request(f"{url}?key={api_key}&city={city}&unit={unit}")
    with urllib.request.urlopen(req, timeout=10) as resp:
        import json
        data = json.loads(resp.read())
    return {
        "temp": f"{data.get('temp', 0):.0f}°{'C' if unit == 'c' else 'F'}",
        "condition": data.get("condition", ""),
    }