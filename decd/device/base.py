"""Device abstraction.

A `Device` describes one piece of supported hardware: USB identity,
geometry, capabilities, and the wire protocol for input parsing and
image upload. The daemon talks to devices only through this interface;
adding a new model means subclassing `Device`, registering it, and
implementing the protocol bits — nothing in the daemon, renderer, or
config layer should need to know which model is plugged in.

Adding a device:

    class StreamDeckXL(Device):
        NAME = "Stream Deck XL"
        VID = 0x0FD9
        PIDS = (0x006C, 0x008F)
        CAPABILITIES = Capabilities(rows=4, cols=8, key_size=96)
        ...

    register(StreamDeckXL)

Devices register themselves on import; `decd/device/__init__.py` imports
each module so the registry is populated by the time the daemon starts.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass


# --- input events --------------------------------------------------------

@dataclass
class KeyState:
    row: int
    col: int
    pressed: bool


@dataclass
class DialState:
    index: int
    rotation: int  # +1 CW, -1 CCW, 0 on press/release
    pressed: bool
    released: bool = False


@dataclass
class TouchEvent:
    kind: str  # "short" | "long" | "drag"
    x: int
    y: int
    x_end: int | None = None
    y_end: int | None = None


InputEvent = KeyState | DialState | TouchEvent


# --- capabilities --------------------------------------------------------

@dataclass(frozen=True)
class Capabilities:
    """Static description of what a device can do.

    `touchscreen` is `(width, height)` if present, `None` if absent.
    `dials` is the count (0 means no rotary encoders).
    """

    rows: int
    cols: int
    key_size: int
    dials: int = 0
    touchscreen: tuple[int, int] | None = None

    @property
    def has_dials(self) -> bool:
        return self.dials > 0

    @property
    def has_touchscreen(self) -> bool:
        return self.touchscreen is not None

    @property
    def key_count(self) -> int:
        return self.rows * self.cols


# --- device base ---------------------------------------------------------

class Device(ABC):
    """A specific piece of Stream Deck-class hardware.

    Implementations are stateless w.r.t. USB transport — the daemon owns
    the HID handle and passes raw bytes in (`parse_input`) and out
    (the `*_reports` builders / `*_report` feature payloads).
    """

    NAME: str = ""              # human-readable, e.g. "Stream Deck Plus"
    VID: int = 0
    PIDS: tuple[int, ...] = ()  # one class can match multiple revisions
    CAPABILITIES: Capabilities = Capabilities(0, 0, 0)

    @classmethod
    def matches(cls, vid: int, pid: int) -> bool:
        return vid == cls.VID and pid in cls.PIDS

    # -- input ------------------------------------------------------------

    @abstractmethod
    def parse_input(self, data: bytes) -> list[InputEvent]:
        """Parse one input HID report into events."""

    # -- output -----------------------------------------------------------

    @abstractmethod
    def key_image_reports(self, row: int, col: int, image: bytes) -> list[bytes]:
        """HID reports to upload `image` to the key at (row, col)."""

    def touchscreen_image_reports(
        self, x: int, y: int, width: int, height: int, image: bytes,
    ) -> list[bytes]:
        """HID reports to upload `image` to a region of the touchscreen.

        Default implementation rejects the call — override on devices
        that have a touchscreen.
        """
        raise NotImplementedError(f"{self.NAME} has no touchscreen")

    @abstractmethod
    def brightness_report(self, level: int) -> bytes:
        """Feature report payload to set screen brightness (0-100)."""

    @abstractmethod
    def reset_report(self) -> bytes:
        """Feature report payload to reset the device to its idle state."""


# --- registry ------------------------------------------------------------

REGISTRY: list[type[Device]] = []


def register(cls: type[Device]) -> type[Device]:
    """Add a device class to the registry. Usable as a decorator."""
    if cls not in REGISTRY:
        REGISTRY.append(cls)
    return cls


def find_for(vid: int, pid: int) -> type[Device] | None:
    for cls in REGISTRY:
        if cls.matches(vid, pid):
            return cls
    return None


def supported_vendor_ids() -> frozenset[int]:
    return frozenset(cls.VID for cls in REGISTRY)


def supported_devices() -> list[type[Device]]:
    return list(REGISTRY)
