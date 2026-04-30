"""USB hotplug detection.

Two backends, picked at runtime:

- **udev** (preferred) — uses `pyudev`'s netlink monitor to react to
  `add` / `remove` uevents the moment the kernel publishes them.
  Filters on the vendor IDs of every registered device class so we only
  wake for relevant changes.
- **polling fallback** — if pyudev isn't installed, the daemon falls
  back to periodic device enumeration in the event loop.

The class exposes a single `pending()` method: returns "add", "remove",
or `None` (no event since the last call). The event loop drains it once
per iteration and reacts accordingly.
"""

from __future__ import annotations

import asyncio
import logging
import threading
from collections import deque
from typing import Any, Deque

from decd.device import supported_vendor_ids

log = logging.getLogger("decd.hotplug")


def _vendor_id_strings() -> frozenset[str]:
    """udev exposes idVendor as a 4-char lowercase hex string."""
    return frozenset(f"{vid:04x}" for vid in supported_vendor_ids())


class HotplugMonitor:
    """udev-backed event source for supported-device USB add/remove
    notifications.

    Falls back gracefully (always returns None) when pyudev is unavailable
    so the polling supervisor in event_loop remains the recovery path.
    """

    def __init__(self) -> None:
        self._queue: Deque[str] = deque(maxlen=64)
        self._lock = threading.Lock()
        self._observer: Any = None
        self._available = False
        # Set during `attach_loop()` so the udev observer thread can wake
        # the asyncio event loop the moment a relevant uevent arrives
        # (instead of waiting up to a full polling interval).
        self._loop: asyncio.AbstractEventLoop | None = None
        self._wake: asyncio.Event | None = None
        try:
            import pyudev  # noqa: F401
        except ImportError:
            log.info("pyudev not available — falling back to polling hotplug")
            return
        self._start_observer()

    def attach_loop(self, loop: asyncio.AbstractEventLoop) -> asyncio.Event:
        """Bind to the asyncio loop and return the wake `Event` to await."""
        self._loop = loop
        self._wake = asyncio.Event()
        return self._wake

    @property
    def available(self) -> bool:
        return self._available

    def _start_observer(self) -> None:
        import pyudev
        try:
            ctx = pyudev.Context()
            mon = pyudev.Monitor.from_netlink(ctx)
            mon.filter_by(subsystem="usb")
            wanted_vids = _vendor_id_strings()

            def handle(device: Any) -> None:
                vid = (device.get("ID_VENDOR_ID")
                       or device.attributes.get("idVendor", b"").decode(errors="ignore"))
                if vid not in wanted_vids:
                    return
                action = device.action
                if action not in ("add", "remove"):
                    return
                with self._lock:
                    self._queue.append(action)
                log.info("udev: %s device %s", action, vid)
                self._signal_wake()

            self._observer = pyudev.MonitorObserver(mon, callback=handle, daemon=True)
            self._observer.start()
            self._available = True
        except Exception:
            log.exception("failed to start udev monitor — using polling fallback")
            self._observer = None

    def pending(self) -> str | None:
        with self._lock:
            if not self._queue:
                # Drained: clear the wake flag so the next sleep blocks
                # until a new event arrives.
                if self._wake is not None and self._wake.is_set():
                    self._wake.clear()
                return None
            return self._queue.popleft()

    def _signal_wake(self) -> None:
        if self._loop is None or self._wake is None:
            return
        self._loop.call_soon_threadsafe(self._wake.set)

    def stop(self) -> None:
        if self._observer is not None:
            try:
                self._observer.stop()
            except Exception:
                pass
            self._observer = None
