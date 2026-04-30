"""Linux HID discovery and interface."""

from __future__ import annotations

import fcntl
import os
from pathlib import Path
from typing import Iterator


VID_ELGATO = 0x0FD9


# --- HID ioctl constants (from <linux/hidraw.h> / <asm-generic/ioctl.h>) ---

_IOC_NRBITS = 8
_IOC_TYPEBITS = 8
_IOC_SIZEBITS = 14

_IOC_NRSHIFT = 0
_IOC_TYPESHIFT = _IOC_NRSHIFT + _IOC_NRBITS
_IOC_SIZESHIFT = _IOC_TYPESHIFT + _IOC_TYPEBITS
_IOC_DIRSHIFT = _IOC_SIZESHIFT + _IOC_SIZEBITS

_IOC_WRITE = 1
_IOC_READ = 2


def _IOC(direction: int, typ: int, nr: int, size: int) -> int:
    return (
        (direction << _IOC_DIRSHIFT)
        | (typ << _IOC_TYPESHIFT)
        | (nr << _IOC_NRSHIFT)
        | (size << _IOC_SIZESHIFT)
    )


def HIDIOCSFEATURE(size: int) -> int:
    """ioctl number for sending a feature report."""
    return _IOC(_IOC_READ | _IOC_WRITE, ord("H"), 0x06, size)


def HIDIOCGFEATURE(size: int) -> int:
    """ioctl number for reading a feature report."""
    return _IOC(_IOC_READ | _IOC_WRITE, ord("H"), 0x07, size)


# --- device discovery -----------------------------------------------------


def find_elgato_devices() -> Iterator[tuple[str, str]]:
    """Find all Elgato HID devices. Yields (hidraw_path, device_path)."""
    hidraw_dir = Path("/sys/class/hidraw")
    if not hidraw_dir.exists():
        return
    for entry in sorted(os.listdir("/dev")):
        if not entry.startswith("hidraw"):
            continue
        hidraw_path = f"/dev/{entry}"
        sysfs_path = hidraw_dir / entry
        try:
            target = sysfs_path.resolve()
        except OSError:
            continue
        for parent in target.parents:
            vendor_file = parent / "idVendor"
            if vendor_file.exists():
                try:
                    vid = vendor_file.read_text().strip()
                except OSError:
                    break
                if vid.lower() == f"{VID_ELGATO:04x}":
                    yield hidraw_path, str(parent)
                break


class LinuxHID:
    """Handle to an open HID device."""

    report_size = 64

    def __init__(self, path: str) -> None:
        self._fd: int | None = None
        self._path = path

    def open(self) -> None:
        self._fd = os.open(self._path, os.O_RDWR | os.O_NONBLOCK)

    def read(self, size: int = 64) -> bytes:
        if self._fd is None:
            raise RuntimeError("Device not open")
        return os.read(self._fd, size)

    def write(self, data: bytes) -> None:
        """Write an output report. data[0] must be the report ID."""
        if self._fd is None:
            raise RuntimeError("Device not open")
        os.write(self._fd, data)

    def send_feature(self, data: bytes) -> None:
        """Send a feature report via HIDIOCSFEATURE. data[0] must be the report ID."""
        if self._fd is None:
            raise RuntimeError("Device not open")
        buf = bytearray(data)
        fcntl.ioctl(self._fd, HIDIOCSFEATURE(len(buf)), buf)

    def get_feature(self, report_id: int, size: int) -> bytes:
        """Read a feature report of the given size (including the report ID byte)."""
        if self._fd is None:
            raise RuntimeError("Device not open")
        buf = bytearray(size)
        buf[0] = report_id
        fcntl.ioctl(self._fd, HIDIOCGFEATURE(size), buf)
        return bytes(buf)

    def close(self) -> None:
        if self._fd is not None:
            try:
                os.close(self._fd)
            except OSError:
                pass
            self._fd = None

    def fileno(self) -> int | None:
        return self._fd
