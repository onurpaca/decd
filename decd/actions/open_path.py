"""Open a file, folder, or application via xdg-open."""

from pathlib import Path

from decd.actions import Action, register_action
from decd.actions._run import run_exec


@register_action("open")
class OpenAction(Action):
    def __init__(self, path: str, **kwargs: object) -> None:
        self.path = str(Path(path).expanduser())

    async def execute(self, ctx: dict[str, object]) -> None:
        await run_exec("xdg-open", self.path)
