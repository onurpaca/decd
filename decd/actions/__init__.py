"""Action base and registry."""

from abc import ABC, abstractmethod
from typing import Any, Callable


class Action(ABC):
    """Action base class. All actions are async so they can sleep / await I/O
    without blocking the event loop."""

    @abstractmethod
    async def execute(self, ctx: dict[str, Any]) -> None:
        raise NotImplementedError


_ACTION_REGISTRY: dict[str, type[Action]] = {}


def register_action(name: str) -> Callable[[type[Action]], type[Action]]:
    """Decorator to register an action type."""
    def deco(cls: type[Action]) -> type[Action]:
        _ACTION_REGISTRY[name] = cls
        return cls
    return deco


def get_action(name: str, params: dict[str, Any]) -> Action:
    """Instantiate an action by name."""
    cls = _ACTION_REGISTRY.get(name)
    if cls is None:
        raise ValueError(f"Unknown action: {name}")
    return cls(**params)


def registered_actions() -> list[str]:
    return sorted(_ACTION_REGISTRY)


# Import action modules so their @register_action decorators run.
from decd.actions import (  # noqa: E402,F401
    back,
    brightness,
    change_page,
    clipboard,
    cooldown,
    dbus,
    delay,
    folder,
    ha,
    ha_service,
    hotkey,
    http,
    media,
    mode,
    mute_mic,
    notify,
    open_path,
    page_nav,
    screenshot,
    set_deck_brightness,
    shell,
    system,
    text,
    url,
    virtual_desktop,
    volume,
    ws_send,
)
