"""Device abstraction and registry.

Importing this package registers every supported device class. The
daemon resolves the right one for a connected USB device via
`find_for(vid, pid)` and instantiates it.
"""

from decd.device.base import (
    Capabilities,
    Device,
    DialState,
    InputEvent,
    KeyState,
    TouchEvent,
    find_for,
    register,
    supported_devices,
    supported_vendor_ids,
)
from decd.device import stream_deck_plus  # noqa: F401  (registers on import)

__all__ = [
    "Capabilities",
    "Device",
    "DialState",
    "InputEvent",
    "KeyState",
    "TouchEvent",
    "find_for",
    "register",
    "supported_devices",
    "supported_vendor_ids",
]
