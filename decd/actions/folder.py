"""Open a page as a folder — pushes current page onto history stack."""

from decd.actions import Action, register_action


@register_action("folder")
class FolderAction(Action):
    def __init__(self, page: str | int, **kwargs: object) -> None:
        self.page = page

    async def execute(self, ctx: dict[str, object]) -> None:
        deck = ctx.get("deck")
        if deck is not None:
            deck.open_folder(self.page)
