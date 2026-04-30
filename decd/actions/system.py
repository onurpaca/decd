"""System actions — lock, sleep, hibernate, logoff, shutdown, reboot."""

from decd.actions import Action, register_action
from decd.actions._run import run_exec, which_any


@register_action("system")
class SystemAction(Action):
    def __init__(self, action: str, **kwargs: object) -> None:
        self.action = action

    async def execute(self, ctx: dict[str, object]) -> None:
        a = self.action
        if a == "lock":
            tool = which_any("loginctl", "xdg-screensaver", "gnome-screensaver-command", "swaylock")
            if tool == "loginctl":
                await run_exec("loginctl", "lock-session")
            elif tool == "xdg-screensaver":
                await run_exec("xdg-screensaver", "lock")
            elif tool == "gnome-screensaver-command":
                await run_exec("gnome-screensaver-command", "-l")
            elif tool == "swaylock":
                await run_exec("swaylock")
        elif a == "sleep" or a == "suspend":
            await run_exec("systemctl", "suspend")
        elif a == "hibernate":
            await run_exec("systemctl", "hibernate")
        elif a == "logoff" or a == "logout":
            tool = which_any("loginctl", "gnome-session-quit", "qdbus")
            if tool == "loginctl":
                await run_exec("loginctl", "terminate-user", "")
            elif tool == "gnome-session-quit":
                await run_exec("gnome-session-quit", "--logout", "--no-prompt")
        elif a == "shutdown" or a == "poweroff":
            await run_exec("systemctl", "poweroff")
        elif a == "reboot" or a == "restart":
            await run_exec("systemctl", "reboot")
