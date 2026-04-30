"""KWin virtual-desktop widget — shows the current desktop's name.

Pairs naturally with the `virtual_desktop_next` action: put both on the
same key and tapping it cycles the desktop while the tile re-renders to
the new name on the next tick. Refresh cadence in the config controls
how snappy the visual update feels (recommended: 500ms or less).

Reads the desktop list + current id from KWin's
`org.kde.KWin.VirtualDesktopManager` DBus interface via `dbus-send`.
Falls back to a generic "VD" label if the query fails (no KWin running,
no dbus-send installed, etc.).
"""

from __future__ import annotations

import logging
import re
import subprocess
from typing import Any

from decd.widgets import register_widget
from decd.widgets.system import _render_tile

log = logging.getLogger("decd.widgets.kwin")

_BUS = "org.kde.KWin"
_PATH = "/VirtualDesktopManager"
_IFACE = "org.kde.KWin.VirtualDesktopManager"

# `desktops` returns `a(iss)` — array of (index, uuid, name). The reply
# alternates int32/string/string lines; pair UUIDs with the name that
# follows them.
_UUID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]+")


def _dbus_get(prop: str, timeout: float = 1.0) -> str:
    """Sync `dbus-send` Get; runs in a widget thread so blocking is fine."""
    try:
        out = subprocess.run(
            [
                "dbus-send", "--print-reply", f"--dest={_BUS}", _PATH,
                "org.freedesktop.DBus.Properties.Get",
                f"string:{_IFACE}", f"string:{prop}",
            ],
            capture_output=True, timeout=timeout, check=False,
        )
        return out.stdout.decode("utf-8", errors="replace") if out.returncode == 0 else ""
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return ""


def _current_desktop_name() -> tuple[str | None, int | None, int]:
    """Return (name, position, total). Empty/None on failure."""
    desktops = _dbus_get("desktops")
    current = _dbus_get("current")
    if not desktops or not current:
        return None, None, 0

    cur_match = _UUID_RE.search(current)
    cur_id = cur_match.group(0) if cur_match else None

    # Walk the reply line by line, collecting (uuid, name) pairs in order.
    # The reply for a(iss) looks like:
    #   array [
    #     struct {
    #       int32 0
    #       string "<uuid>"
    #       string "<name>"
    #     }
    #     struct {
    #       int32 1
    #       string "<uuid>"
    #       string "<name>"
    #     }
    #     ...
    pairs: list[tuple[str, str]] = []
    pending_uuid: str | None = None
    for line in desktops.splitlines():
        line = line.strip()
        if not line.startswith("string "):
            continue
        match = re.match(r'string "([^"]*)"', line)
        if not match:
            continue
        val = match.group(1)
        if pending_uuid is None and _UUID_RE.fullmatch(val):
            pending_uuid = val
        elif pending_uuid is not None:
            pairs.append((pending_uuid, val))
            pending_uuid = None

    total = len(pairs)
    if not total or cur_id is None:
        return None, None, total

    for i, (uid, name) in enumerate(pairs):
        if uid == cur_id:
            return name or f"Desktop {i + 1}", i + 1, total
    return None, None, total


@register_widget("virtual_desktop")
def render_virtual_desktop(
    fallback: str = "VD",
    show_position: bool = True,
    color: str = "#ffffff",
    **_: object,
) -> bytes:
    name, pos, total = _current_desktop_name()
    if name is None:
        return _render_tile(fallback, value_color=color)
    return _render_tile(name, value_color=color, value_size_max=52)
