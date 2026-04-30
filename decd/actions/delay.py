"""Delay — wait N seconds inside a multi-action sequence."""

import asyncio

from decd.actions import Action, register_action


@register_action("delay")
class DelayAction(Action):
    def __init__(self, seconds: float = 0.0, ms: int | None = None, **kwargs: object) -> None:
        self.seconds = float(ms) / 1000 if ms is not None else float(seconds)

    async def execute(self, ctx: dict[str, object]) -> None:
        if self.seconds > 0:
            await asyncio.sleep(self.seconds)
