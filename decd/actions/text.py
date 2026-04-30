"""Type a string into the active window — xdotool / wtype / ydotool."""

from decd.actions import Action, register_action
from decd.actions._run import run_exec, which_any


@register_action("text")
class TextAction(Action):
    def __init__(self, text: str, delay_ms: int = 12, **kwargs: object) -> None:
        self.text = text
        self.delay_ms = delay_ms

    async def execute(self, ctx: dict[str, object]) -> None:
        tool = which_any("xdotool", "wtype", "ydotool")
        if tool == "xdotool":
            await run_exec("xdotool", "type", "--delay", str(self.delay_ms), "--", self.text)
        elif tool == "wtype":
            await run_exec("wtype", "--", self.text)
        elif tool == "ydotool":
            await run_exec("ydotool", "type", "--", self.text)
