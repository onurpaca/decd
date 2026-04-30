"""Screen brightness action — wraps brightnessctl / xbacklight."""

from decd.actions import Action, register_action
from decd.actions._run import run_exec, which_any


@register_action("brightness")
class BrightnessAction(Action):
    def __init__(self, action: str = "up", step: int = 10, **kwargs: object) -> None:
        self.action = action
        self.step = step

    async def execute(self, ctx: dict[str, object]) -> None:
        tool = which_any("brightnessctl", "xbacklight")
        if tool == "brightnessctl":
            if self.action == "up":
                await run_exec("brightnessctl", "set", f"{self.step}%+")
            elif self.action == "down":
                await run_exec("brightnessctl", "set", f"{self.step}%-")
            elif self.action == "max":
                await run_exec("brightnessctl", "set", "100%")
            elif self.action == "min":
                await run_exec("brightnessctl", "set", "1%")
        elif tool == "xbacklight":
            if self.action == "up":
                await run_exec("xbacklight", f"-inc", str(self.step))
            elif self.action == "down":
                await run_exec("xbacklight", f"-dec", str(self.step))
            elif self.action == "max":
                await run_exec("xbacklight", "-set", "100")
            elif self.action == "min":
                await run_exec("xbacklight", "-set", "1")
