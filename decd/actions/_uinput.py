"""Pure-stdlib virtual keyboard via /dev/uinput.

Used as a Wayland-compatible fallback when neither wtype, xdotool, nor
ydotool is installed. Requires the user to be in the `input` group (or
otherwise have write access to /dev/uinput) — modern Fedora/Arch ship
that group by default.

The injected device is a generic key-only uinput keyboard. Compositors
treat it as a real keyboard so all global focus / IME rules apply.
"""

from __future__ import annotations

import fcntl
import logging
import os
import struct
import threading
import time
from typing import Iterable

log = logging.getLogger("decd.actions._uinput")

# Linux uinput ioctls (encoded for x86_64 / aarch64; same encoding on
# both because the uinput interface uses fixed sizeof(int)). See
# <linux/uinput.h> + <asm-generic/ioctl.h>:
#   UI_SET_EVBIT  = _IOW('U', 100, int)
#   UI_SET_KEYBIT = _IOW('U', 101, int)
#   UI_DEV_CREATE = _IO('U', 1)
#   UI_DEV_DESTROY= _IO('U', 2)
UI_SET_EVBIT = 0x40045564
UI_SET_KEYBIT = 0x40045565
UI_DEV_CREATE = 0x5501
UI_DEV_DESTROY = 0x5502

EV_SYN = 0
EV_KEY = 1
SYN_REPORT = 0

# Subset of <linux/input-event-codes.h> we need. Keys are accepted in any
# case; the lookup is case-insensitive.
_KEY_NAMES: dict[str, int] = {
    # modifiers
    "ctrl": 29, "control": 29,
    "shift": 42,
    "alt": 56,
    "super": 125, "meta": 125, "win": 125, "logo": 125,
    # navigation
    "tab": 15,
    "page_up": 104, "pageup": 104,
    "page_down": 109, "pagedown": 109,
    "left": 105,
    "right": 106,
    "up": 103,
    "down": 108,
    "home": 102,
    "end": 107,
    # whitespace + control
    "space": 57,
    "return": 28, "enter": 28,
    "escape": 1, "esc": 1,
    "backspace": 14,
    "delete": 111, "del": 111,
    # f-keys
    "f1": 59, "f2": 60, "f3": 61, "f4": 62, "f5": 63, "f6": 64,
    "f7": 65, "f8": 66, "f9": 67, "f10": 68, "f11": 87, "f12": 88,
    # letters
    **{c: 30 + i for i, c in enumerate("a")},  # placeholder, expanded below
}

# Letters a-z (KEY_A=30..KEY_Z=44 — actual layout: a=30, b=48, c=46, ...)
# Use scancode lookup table from <linux/input-event-codes.h>:
_LETTERS = {
    "a": 30, "b": 48, "c": 46, "d": 32, "e": 18, "f": 33, "g": 34,
    "h": 35, "i": 23, "j": 36, "k": 37, "l": 38, "m": 50, "n": 49,
    "o": 24, "p": 25, "q": 16, "r": 19, "s": 31, "t": 20, "u": 22,
    "v": 47, "w": 17, "x": 45, "y": 21, "z": 44,
}
_DIGITS = {str(i): code for i, code in enumerate(
    [11, 2, 3, 4, 5, 6, 7, 8, 9, 10]  # 0..9
)}
_KEY_NAMES.update(_LETTERS)
_KEY_NAMES.update(_DIGITS)


def lookup(name: str) -> int | None:
    """Map a keysym-ish name (`Tab`, `ctrl`, `Page_Down`, `f5`, `a`, `1`)
    to a Linux scancode. Returns None for unknowns."""
    return _KEY_NAMES.get(name.strip().lower().replace(" ", "_"))


def _build_user_dev(name: str = "decd-virtual-kbd") -> bytes:
    """Pack a `uinput_user_dev` struct (1116 bytes on Linux)."""
    name_b = name.encode("utf-8")[:79].ljust(80, b"\0")
    # input_id: bustype=USB(3), vendor=0x1d50 (OpenMoko), product=0x6017, version=1
    id_b = struct.pack("HHHH", 3, 0x1d50, 0x6017, 1)
    ff_effects_max_b = struct.pack("I", 0)
    abs_arr = struct.pack("64i", *([0] * 64))
    return name_b + id_b + ff_effects_max_b + abs_arr * 4


class UInputKeyboard:
    """Singleton keyboard device. The first chord() call opens the device;
    subsequent ones reuse it. Idempotent close() on shutdown."""

    _instance: "UInputKeyboard | None" = None
    _lock = threading.Lock()
    _failed = False

    @classmethod
    def get(cls) -> "UInputKeyboard | None":
        if cls._failed:
            return None
        with cls._lock:
            if cls._instance is not None:
                return cls._instance
            try:
                inst = cls()
                inst._open()
                cls._instance = inst
                return inst
            except OSError as exc:
                log.warning("uinput unavailable: %s", exc)
                cls._failed = True
                return None

    def __init__(self) -> None:
        self.fd: int = -1

    def _open(self) -> None:
        self.fd = os.open("/dev/uinput", os.O_WRONLY | os.O_NONBLOCK)
        fcntl.ioctl(self.fd, UI_SET_EVBIT, EV_SYN)
        fcntl.ioctl(self.fd, UI_SET_EVBIT, EV_KEY)
        for code in set(_KEY_NAMES.values()):
            fcntl.ioctl(self.fd, UI_SET_KEYBIT, code)
        os.write(self.fd, _build_user_dev())
        fcntl.ioctl(self.fd, UI_DEV_CREATE)
        # Some compositors / consumers need a tick to register the new device
        # before they'll route events from it.
        time.sleep(0.05)

    def _emit(self, type_: int, code: int, value: int) -> None:
        # input_event: timeval (sec long, usec long) + uint16 type + uint16 code + int32 value.
        ev = struct.pack("@llHHi", 0, 0, type_, code, value)
        os.write(self.fd, ev)

    def _syn(self) -> None:
        self._emit(EV_SYN, SYN_REPORT, 0)

    def chord(self, mods: Iterable[int], key: int | None) -> None:
        for m in mods:
            self._emit(EV_KEY, m, 1)
        if key is not None:
            self._emit(EV_KEY, key, 1)
            self._syn()
            self._emit(EV_KEY, key, 0)
            self._syn()
        for m in reversed(list(mods)):
            self._emit(EV_KEY, m, 0)
        self._syn()

    def close(self) -> None:
        if self.fd >= 0:
            try:
                fcntl.ioctl(self.fd, UI_DEV_DESTROY)
            except OSError:
                pass
            os.close(self.fd)
            self.fd = -1
