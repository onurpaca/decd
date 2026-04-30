"""Go back — pops the last pushed page from the history stack."""

from decd.actions import Action, register_action


@register_action("back")
class BackAction(Action):
    def __init__(self, **kwargs: object) -> None:
        pass

    async def execute(self, ctx: dict[str, object]) -> None:
        deck = ctx.get("deck")
        if deck is not None:
            deck.go_back()
