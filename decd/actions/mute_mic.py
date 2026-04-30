"""Mute / unmute / toggle the default microphone source."""

from decd.actions import Action, register_action
from decd.actions._run import run_exec, which_any


@register_action("mute_mic")
class MuteMicAction(Action):
    def __init__(self, action: str = "toggle", **kwargs: object) -> None:
        self.action = action

    async def execute(self, ctx: dict[str, object]) -> None:
        tool = which_any("wpctl", "pactl", "amixer")
        if tool == "wpctl":
            src = "@DEFAULT_AUDIO_SOURCE@"
            if self.action == "mute":
                await run_exec("wpctl", "set-mute", src, "1")
            elif self.action == "unmute":
                await run_exec("wpctl", "set-mute", src, "0")
            else:
                await run_exec("wpctl", "set-mute", src, "toggle")
        elif tool == "pactl":
            src = "@DEFAULT_SOURCE@"
            if self.action == "mute":
                await run_exec("pactl", "set-source-mute", src, "1")
            elif self.action == "unmute":
                await run_exec("pactl", "set-source-mute", src, "0")
            else:
                await run_exec("pactl", "set-source-mute", src, "toggle")
        elif tool == "amixer":
            if self.action == "mute":
                await run_exec("amixer", "set", "Capture", "nocap")
            elif self.action == "unmute":
                await run_exec("amixer", "set", "Capture", "cap")
            else:
                await run_exec("amixer", "set", "Capture", "toggle")
