"""Media control via playerctl — play/pause/next/previous/stop."""

from decd.actions import Action, register_action
from decd.actions._run import run_exec, which_any


_ALIASES = {
    "play_pause": "play-pause",
    "toggle": "play-pause",
    "next": "next",
    "previous": "previous",
    "prev": "previous",
    "stop": "stop",
    "play": "play",
    "pause": "pause",
}


@register_action("media")
class MediaAction(Action):
    def __init__(self, action: str = "play_pause", player: str = "", **kwargs: object) -> None:
        self.action = _ALIASES.get(action, action)
        self.player = player

    async def execute(self, ctx: dict[str, object]) -> None:
        if which_any("playerctl") is None:
            return
        argv = ["playerctl"]
        if self.player:
            argv += ["--player", self.player]
        argv.append(self.action)
        await run_exec(*argv)
