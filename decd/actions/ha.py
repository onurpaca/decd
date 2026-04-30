"""Home Assistant toggle action."""

from decd.actions import Action, register_action


@register_action("ha_toggle")
class HAToggleAction(Action):
    def __init__(self, entity_id: str, source: str = "ha", **kwargs: object) -> None:
        self.entity_id = entity_id
        self.source = source

    async def execute(self, ctx: dict[str, object]) -> None:
        sources = ctx.get("sources") or {}
        ha = sources.get(self.source) if isinstance(sources, dict) else None
        if ha is None:
            ha = ctx.get("ha_client")
        if ha is None:
            return
        await ha.call_service(
            "homeassistant", "toggle", {"entity_id": self.entity_id}
        )
