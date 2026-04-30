"""Shell subprocess action."""

from decd.actions import Action, register_action
from decd.actions._run import spawn_shell


@register_action("shell")
class ShellAction(Action):
    def __init__(self, command: str, wait: bool = False, **kwargs: object) -> None:
        self.command = command
        self.wait = wait

    async def execute(self, ctx: dict[str, object]) -> None:
        import asyncio
        if self.wait:
            proc = await asyncio.create_subprocess_shell(
                self.command,
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            await proc.wait()
        else:
            await spawn_shell(self.command)
