"""Open a URL in the default browser via xdg-open."""

from decd.actions import Action, register_action
from decd.actions._run import run_exec


@register_action("url")
class UrlAction(Action):
    def __init__(self, url: str, **kwargs: object) -> None:
        self.url = url

    async def execute(self, ctx: dict[str, object]) -> None:
        await run_exec("xdg-open", self.url)
