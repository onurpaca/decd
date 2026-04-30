"""Home Assistant service call action."""

from typing import Any

from decd.actions import Action, register_action


@register_action("ha_service")
class HAServiceAction(Action):
    def __init__(
        self,
        domain: str,
        service: str,
        entity_id: str = "",
        data: dict[str, Any] | None = None,
        source: str = "ha",
        **kwargs: object,
    ) -> None:
        self.domain = domain
        self.service = service
        self.entity_id = entity_id
        self.data = data or {}
        self.source = source

    async def execute(self, ctx: dict[str, object]) -> None:
        sources = ctx.get("sources") or {}
        ha = sources.get(self.source) if isinstance(sources, dict) else None
        if ha is None:
            ha = ctx.get("ha_client")
        if ha is None:
            return
        payload: dict[str, Any] = dict(self.data)
        if self.entity_id:
            payload["entity_id"] = self.entity_id
        await ha.call_service(self.domain, self.service, payload)
