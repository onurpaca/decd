"""DBus send action."""

from decd.actions import Action, register_action
from decd.actions._run import run_exec


@register_action("dbus")
class DBusAction(Action):
    def __init__(
        self,
        destination: str,
        path: str,
        interface: str,
        member: str,
        body: str = "",
        **kwargs: object,
    ) -> None:
        self.destination = destination
        self.path = path
        self.interface = interface
        self.member = member
        self.body = body

    async def execute(self, ctx: dict[str, object]) -> None:
        argv = [
            "dbus-send",
            "--print-reply",
            f"--dest={self.destination}",
            self.path,
            f"{self.interface}.{self.member}",
        ]
        if self.body:
            argv.append(self.body)
        await run_exec(*argv)
