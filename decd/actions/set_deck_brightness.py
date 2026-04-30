"""Set the Stream Deck device brightness."""

from decd.actions import Action, register_action


@register_action("set_deck_brightness")
class SetDeckBrightnessAction(Action):
    def __init__(
        self,
        level: int | None = None,
        delta: int | None = None,
        **kwargs: object,
    ) -> None:
        self.level = level
        self.delta = delta

    async def execute(self, ctx: dict[str, object]) -> None:
        deck = ctx.get("deck")
        if deck is None:
            return
        if self.level is not None:
            deck.adjust_brightness(set_to=int(self.level))
        elif self.delta is not None:
            deck.adjust_brightness(delta=int(self.delta))
