"""next_page / previous_page — cycle through the flat page list."""

from decd.actions import Action, register_action


@register_action("next_page")
class NextPageAction(Action):
    def __init__(self, wrap: bool = True, **kwargs: object) -> None:
        self.wrap = wrap

    async def execute(self, ctx: dict[str, object]) -> None:
        deck = ctx.get("deck")
        if deck is not None:
            deck.step_page(1, wrap=self.wrap)


@register_action("previous_page")
class PreviousPageAction(Action):
    def __init__(self, wrap: bool = True, **kwargs: object) -> None:
        self.wrap = wrap

    async def execute(self, ctx: dict[str, object]) -> None:
        deck = ctx.get("deck")
        if deck is not None:
            deck.step_page(-1, wrap=self.wrap)
