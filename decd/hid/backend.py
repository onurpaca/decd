"""Abstract HID interface."""

from abc import ABC, abstractmethod


class HIDBackend(ABC):
    """Abstract HID backend — the seam for Win/Mac later."""

    @abstractmethod
    def open(self, device_path: str) -> None:
        """Open HID device."""
        raise NotImplementedError

    @abstractmethod
    def read(self, size: int) -> bytes:
        """Read HID report."""
        raise NotImplementedError

    @abstractmethod
    def write(self, data: bytes) -> None:
        """Write HID report."""
        raise NotImplementedError

    @abstractmethod
    def close(self) -> None:
        """Close HID device."""
        raise NotImplementedError