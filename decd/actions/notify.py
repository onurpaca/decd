"""Desktop notification action — wraps `notify-send` (or `dunstify`)."""

from __future__ import annotations

from decd.actions import Action, register_action
from decd.actions._run import run_exec, which_any


@register_action("notify")
class NotifyAction(Action):
    """Show a desktop notification.

    summary    : title (required)
    body       : message body
    urgency    : low | normal | critical
    icon       : icon name (e.g. "dialog-information") or absolute path
    app_name   : application name shown in some shells
    expire_ms  : auto-dismiss after N ms (-1 = use default, 0 = never)
    """

    def __init__(
        self,
        summary: str,
        body: str = "",
        urgency: str = "normal",
        icon: str = "",
        app_name: str = "decd",
        expire_ms: int = -1,
        **kwargs: object,
    ) -> None:
        self.summary = summary
        self.body = body
        self.urgency = urgency
        self.icon = icon
        self.app_name = app_name
        self.expire_ms = int(expire_ms)

    async def execute(self, ctx: dict[str, object]) -> None:
        tool = which_any("notify-send", "dunstify")
        if tool is None:
            return
        argv: list[str] = [tool, "-u", self.urgency, "-a", self.app_name]
        if self.icon:
            argv += ["-i", self.icon]
        if self.expire_ms >= 0:
            argv += ["-t", str(self.expire_ms)]
        argv.append(self.summary)
        if self.body:
            argv.append(self.body)
        await run_exec(*argv)
