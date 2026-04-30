"""Volume action — wraps amixer / pactl / wpctl."""

from decd.actions import Action, register_action
from decd.actions._run import run_exec, which_any


@register_action("volume")
class VolumeAction(Action):
    def __init__(
        self,
        action: str = "toggle",
        control: str = "Master",
        step: int = 5,
        **kwargs: object,
    ) -> None:
        self.action = action
        self.control = control
        self.step = step

    async def execute(self, ctx: dict[str, object]) -> None:
        tool = which_any("wpctl", "pactl", "amixer")
        if tool == "wpctl":
            sink = "@DEFAULT_AUDIO_SINK@"
            if self.action == "mute":
                await run_exec("wpctl", "set-mute", sink, "1")
            elif self.action == "unmute":
                await run_exec("wpctl", "set-mute", sink, "0")
            elif self.action == "up":
                await run_exec("wpctl", "set-volume", sink, f"{self.step / 100:.2f}+")
            elif self.action == "down":
                await run_exec("wpctl", "set-volume", sink, f"{self.step / 100:.2f}-")
            else:
                await run_exec("wpctl", "set-mute", sink, "toggle")
        elif tool == "pactl":
            sink = "@DEFAULT_SINK@"
            if self.action == "mute":
                await run_exec("pactl", "set-sink-mute", sink, "1")
            elif self.action == "unmute":
                await run_exec("pactl", "set-sink-mute", sink, "0")
            elif self.action == "up":
                await run_exec("pactl", "set-sink-volume", sink, f"+{self.step}%")
            elif self.action == "down":
                await run_exec("pactl", "set-sink-volume", sink, f"-{self.step}%")
            else:
                await run_exec("pactl", "set-sink-mute", sink, "toggle")
        elif tool == "amixer":
            if self.action == "mute":
                await run_exec("amixer", "set", self.control, "mute")
            elif self.action == "unmute":
                await run_exec("amixer", "set", self.control, "unmute")
            elif self.action == "up":
                await run_exec("amixer", "set", self.control, f"{self.step}%+")
            elif self.action == "down":
                await run_exec("amixer", "set", self.control, f"{self.step}%-")
            else:
                await run_exec("amixer", "set", self.control, "toggle")
