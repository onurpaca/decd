"""Clock / date widget — uses the shared `_render_tile` template so its
visual style matches the system metric widgets (cpu, memory): big bold
value on top, decorative icon below. Auto-picks a clock or calendar icon
based on whether the format string carries time or date specifiers."""

from datetime import datetime

from decd.widgets import register_widget
from decd.widgets.system import _render_tile


_TIME_TOKENS = ("%H", "%I", "%M", "%S", "%p", "%R", "%T")
_DATE_TOKENS = ("%Y", "%y", "%m", "%d", "%B", "%b", "%A", "%a", "%j")


def _pick_icon(fmt: str, explicit: str | None) -> str:
    if explicit:
        return explicit
    has_time = any(t in fmt for t in _TIME_TOKENS)
    has_date = any(t in fmt for t in _DATE_TOKENS)
    if has_date and not has_time:
        return "calendar.png"
    return "clock.png"


@register_widget("clock")
def render_clock(format: str = "%H:%M", color: str = "#ffffff",
                 icon: str | None = None, **_: object) -> bytes:
    now = datetime.now().strftime(format)
    return _render_tile(now, icon=_pick_icon(format, icon), value_color=color)
