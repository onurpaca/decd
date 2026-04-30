"""Flat page switch (no history)."""

from decd.actions import Action, register_action


@register_action("change_page")
class ChangePageAction(Action):
    def __init__(self, page: str | int, **kwargs: object) -> None:
        self.page = page

    async def execute(self, ctx: dict[str, object]) -> None:
        deck = ctx.get("deck")
        if deck is not None:
            deck.change_page(self.page)
