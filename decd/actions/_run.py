"""Shared helpers for running external commands from actions."""

from __future__ import annotations

import asyncio
import logging
import shutil

log = logging.getLogger("decd.actions")


async def run_exec(*argv: str, check: bool = False) -> int:
    """Run a command with argv, await completion, return exit code.

    Discards stdout/stderr. Logs tool-not-found once.
    """
    if not argv:
        return 0
    if shutil.which(argv[0]) is None:
        log.warning("command not found: %s", argv[0])
        return 127
    proc = await asyncio.create_subprocess_exec(
        *argv,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
    )
    return await proc.wait()


async def spawn_shell(command: str) -> None:
    """Launch a shell command detached (fire-and-forget).

    Used for actions that should not block the sequence — e.g. opening apps.
    """
    await asyncio.create_subprocess_shell(
        command,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
        stdin=asyncio.subprocess.DEVNULL,
    )


def which_any(*candidates: str) -> str | None:
    """Return the first candidate command found on PATH."""
    for c in candidates:
        if shutil.which(c):
            return c
    return None
