"""Clipboard action — copies a fixed text to the system clipboard."""

from __future__ import annotations

import asyncio
import logging
import shutil

from decd.actions import Action, register_action
from decd.actions._run import which_any

log = logging.getLogger("decd.actions.clipboard")


@register_action("clipboard")
class ClipboardAction(Action):
    """Copy a string to the clipboard.

    text       : the literal text to copy (required)
    primary    : if true, use the X11 primary selection (X11 only)
    """

    def __init__(self, text: str = "", primary: bool = False, **kwargs: object) -> None:
        self.text = text
        self.primary = bool(primary)

    async def execute(self, ctx: dict[str, object]) -> None:
        if not self.text:
            return
        tool = which_any("wl-copy", "xclip", "xsel")
        if tool is None:
            log.warning("no clipboard tool found (install wl-clipboard, xclip, or xsel)")
            return
        if tool == "wl-copy":
            argv = [tool]
            if self.primary:
                argv.append("--primary")
        elif tool == "xclip":
            argv = [tool, "-selection", "primary" if self.primary else "clipboard"]
        else:  # xsel
            argv = [tool, "-i", "-p" if self.primary else "-b"]
        proc = await asyncio.create_subprocess_exec(
            *argv,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        try:
            await proc.communicate(self.text.encode())
        except Exception:
            log.exception("clipboard copy failed")
