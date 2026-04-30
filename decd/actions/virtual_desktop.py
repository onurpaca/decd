"""KWin virtual-desktop navigation.

`virtual_desktop_next` / `virtual_desktop_prev` walk KWin's desktop list
via the org.kde.KWin.VirtualDesktopManager DBus interface and switch
to the neighbouring one, **wrapping** at the ends so the user always
ends up on a real desktop. This is more reliable than rebinding KWin
shortcuts since it doesn't depend on the user's `navigationWrappingAround`
setting.

Implementation: shell out to `dbus-send` (always available with KDE),
parse the current id + ordered desktop ids out of the reply, compute
the new index, and Set the `current` property to the chosen id.
"""

from __future__ import annotations

import asyncio
import logging
import re
from typing import Any

from decd.actions import Action, register_action
from decd.actions._run import which_any

log = logging.getLogger("decd.actions.virtual_desktop")

_BUS = "org.kde.KWin"
_PATH = "/VirtualDesktopManager"
_IFACE = "org.kde.KWin.VirtualDesktopManager"

# Desktop IDs are UUIDs in `desktops`; matches `a(iss)` array entries
# where the second string (the id) looks like an 8-4-4-4-12 hex group.
_ID_RE = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]+")


async def _dbus_get(prop: str) -> str:
    """Run `dbus-send Properties.Get` and return its raw stdout."""
    proc = await asyncio.create_subprocess_exec(
        "dbus-send", "--print-reply", f"--dest={_BUS}", _PATH,
        "org.freedesktop.DBus.Properties.Get",
        f"string:{_IFACE}", f"string:{prop}",
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
    )
    out, _ = await proc.communicate()
    return out.decode("utf-8", errors="replace")


async def _dbus_set_current(desktop_id: str) -> None:
    # `--print-reply` blocks until KWin actually applies the change;
    # without it dbus-send returns the moment the message is dispatched
    # and KWin may still be processing when our caller polls again.
    proc = await asyncio.create_subprocess_exec(
        "dbus-send", "--print-reply", f"--dest={_BUS}", _PATH,
        "org.freedesktop.DBus.Properties.Set",
        f"string:{_IFACE}", "string:current",
        f"variant:string:{desktop_id}",
        stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
    )
    await proc.wait()


async def _list_desktops() -> tuple[list[str], str | None]:
    """Return (ordered_ids, current_id). Both empty/None on failure."""
    if which_any("dbus-send") is None:
        return [], None
    desktops_out = await _dbus_get("desktops")
    current_out = await _dbus_get("current")
    ids = _ID_RE.findall(desktops_out)
    cur_match = _ID_RE.search(current_out)
    return ids, (cur_match.group(0) if cur_match else None)


async def _step(delta: int) -> None:
    ids, current = await _list_desktops()
    if not ids or current is None:
        log.debug("virtual_desktop: KWin DBus query failed")
        return
    try:
        idx = ids.index(current)
    except ValueError:
        idx = 0
    new_idx = (idx + delta) % len(ids)
    if ids[new_idx] == current:
        return
    await _dbus_set_current(ids[new_idx])


@register_action("virtual_desktop_next")
class NextDesktopAction(Action):
    def __init__(self, **kwargs: object) -> None:
        pass

    async def execute(self, ctx: dict[str, Any]) -> None:
        await _step(+1)


@register_action("virtual_desktop_prev")
class PrevDesktopAction(Action):
    def __init__(self, **kwargs: object) -> None:
        pass

    async def execute(self, ctx: dict[str, Any]) -> None:
        await _step(-1)
