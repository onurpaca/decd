"""Screenshot action — tries gnome-screenshot, grim, scrot, spectacle."""

from pathlib import Path

from decd.actions import Action, register_action
from decd.actions._run import run_exec, which_any


@register_action("screenshot")
class ScreenshotAction(Action):
    def __init__(
        self,
        path: str = "~/Pictures/screenshot.png",
        region: str = "full",
        **kwargs: object,
    ) -> None:
        self.path = str(Path(path).expanduser())
        self.region = region  # "full" | "window" | "select"

    async def execute(self, ctx: dict[str, object]) -> None:
        tool = which_any("grim", "gnome-screenshot", "scrot", "spectacle")
        if tool == "grim":
            await run_exec("grim", self.path)
        elif tool == "gnome-screenshot":
            argv = ["gnome-screenshot", "-f", self.path]
            if self.region == "window":
                argv.insert(1, "-w")
            elif self.region == "select":
                argv.insert(1, "-a")
            await run_exec(*argv)
        elif tool == "scrot":
            argv = ["scrot", self.path]
            if self.region == "select":
                argv.insert(1, "-s")
            elif self.region == "window":
                argv.insert(1, "-u")
            await run_exec(*argv)
        elif tool == "spectacle":
            await run_exec("spectacle", "-b", "-n", "-o", self.path)
