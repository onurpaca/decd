"""Send a message to a configured WebSocket source."""

from typing import Any

from decd.actions import Action, register_action


@register_action("ws_send")
class WSSendAction(Action):
    """Send a payload to the named source.

    `payload` may be a dict (sent as JSON) or a string (sent verbatim).
    `text` is a convenience alias for a string payload.
    """

    def __init__(
        self,
        source: str,
        payload: dict[str, Any] | str | None = None,
        text: str | None = None,
        **kwargs: object,
    ) -> None:
        self.source = source
        if payload is None and text is not None:
            payload = text
        self.payload = payload

    async def execute(self, ctx: dict[str, object]) -> None:
        if self.payload is None:
            return
        sources = ctx.get("sources")
        if not isinstance(sources, dict):
            return
        src = sources.get(self.source)
        if src is None:
            return
        await src.send(self.payload)
