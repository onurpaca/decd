"""Daemon: Stream Deck event loop and page management."""

from __future__ import annotations

import asyncio
import errno
import logging
import re
import signal
import sys
import time
from dataclasses import dataclass, field
from io import BytesIO
from pathlib import Path
from typing import Any

from PIL import Image

from decd.actions import get_action
from decd.bindings import Bind, BindManager, parse_bind
from decd.config import Config, resolve_icon
from decd.hotplug import HotplugMonitor
from decd.triggers import TriggerManager, parse_triggers
from decd.widgets import render_widget
from decd.device import (
    Device,
    DialState,
    KeyState,
    TouchEvent,
    find_for,
    supported_vendor_ids,
)
from decd.hid.usbdevfs import USBHID, find_devices
from decd.sources import Source, make_source
from decd.renderer import (
    KeyFrames,
    compose_key,
    compose_touchscreen,
    compose_touchscreen_zone,
)  # noqa: F401

logging.basicConfig(level=logging.INFO, format="%(name)s: %(message)s")
log = logging.getLogger("decd")


# --- config models -------------------------------------------------------


@dataclass
class KeyConfig:
    position: tuple[int, int]
    icon: str | None
    label: str | None
    actions: list[dict] = field(default_factory=list)
    hold_actions: list[dict] = field(default_factory=list)
    hold_ms: int = 500
    bind: Bind | None = None
    widget: dict | None = None


@dataclass
class DialConfig:
    index: int
    icon: str | None
    label: str | None
    press: list[dict] = field(default_factory=list)
    rotate_cw: list[dict] = field(default_factory=list)
    rotate_ccw: list[dict] = field(default_factory=list)
    bind: Bind | None = None


@dataclass
class Page:
    name: str
    id: Any
    brightness: int
    keys: list[KeyConfig]
    dials: list[DialConfig]
    touchscreen_wallpaper: str | None


def _as_actions(value: Any) -> list[dict]:
    if value is None:
        return []
    if isinstance(value, dict):
        return [value]
    if isinstance(value, list):
        return [v for v in value if isinstance(v, dict)]
    return []


def load_pages(config: Config) -> list[Page]:
    pages: list[Page] = []
    for page_data in config.pages():
        keys: list[KeyConfig] = []
        for key_data in page_data.get("keys", []) or []:
            pos = key_data.get("position", [0, 0])
            # Config writes positions as [x, y] = [column, row].
            # Internally we keep (row, col); the device class turns
            # (row, col) into the wire-level key index.
            x, y = int(pos[0]), int(pos[1])
            widget_spec = key_data.get("widget")
            if not isinstance(widget_spec, dict):
                widget_spec = None
            keys.append(
                KeyConfig(
                    position=(y, x),
                    icon=key_data.get("icon"),
                    label=key_data.get("label"),
                    actions=_as_actions(key_data.get("actions")),
                    hold_actions=_as_actions(key_data.get("hold")),
                    hold_ms=int(key_data.get("hold_ms", 500)),
                    bind=parse_bind(key_data.get("bind")),
                    widget=widget_spec,
                )
            )
        dials: list[DialConfig] = []
        for dial_data in page_data.get("dials", []) or []:
            dials.append(
                DialConfig(
                    index=int(dial_data.get("index", 0)),
                    icon=dial_data.get("icon"),
                    label=dial_data.get("label"),
                    press=_as_actions(dial_data.get("actions")),
                    rotate_cw=_as_actions(dial_data.get("rotate_cw")),
                    rotate_ccw=_as_actions(dial_data.get("rotate_ccw")),
                    bind=parse_bind(dial_data.get("bind")),
                )
            )
        pages.append(
            Page(
                name=page_data.get("name", ""),
                id=page_data.get("id", 0),
                brightness=int(page_data.get("brightness", config.brightness())),
                keys=keys,
                dials=dials,
                touchscreen_wallpaper=(page_data.get("touchscreen") or {}).get("wallpaper"),
            )
        )
    return pages


def _resolve_wallpaper(path: str, config_dir: Path) -> Path | None:
    p = Path(path)
    if p.is_absolute() and p.exists():
        return p
    candidate = config_dir / path
    if candidate.exists():
        return candidate
    bundled = Path(__file__).parent / "assets"
    for alt in (bundled / path, bundled / "wallpapers" / p.name):
        if alt.exists():
            return alt
    return None


def render_touchscreen(
    page: Page,
    config_dir: Path,
    binds: "BindManager | None" = None,
    page_idx: int = 0,
) -> bytes:
    wallpaper_path: Path | None = None
    if page.touchscreen_wallpaper:
        wallpaper_path = _resolve_wallpaper(page.touchscreen_wallpaper, config_dir)
    dials: list[tuple[Path | None, str | None]] = []
    for i in range(4):
        d = next((d for d in page.dials if d.index == i), None)
        if d is None:
            dials.append((None, None))
            continue
        if binds is not None:
            icon, label = binds.effective_dial(page_idx, d)
        else:
            icon, label = d.icon, d.label
        icon_path = resolve_icon(icon, config_dir) if icon else None
        dials.append((icon_path, label))
    return compose_touchscreen(wallpaper_path, dials)


_DURATION_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*(s|sec|m|min|h|hr)?\s*$", re.IGNORECASE)
_DURATION_MULT = {"s": 1, "sec": 1, "m": 60, "min": 60, "h": 3600, "hr": 3600, "": 1}


def parse_duration(value: Any, default: float = 60.0) -> float:
    """Parse a duration like `30s`, `5m`, `1h`, or a bare number-of-seconds."""
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        m = _DURATION_RE.match(value)
        if m:
            n = float(m.group(1))
            unit = (m.group(2) or "").lower()
            return n * _DURATION_MULT[unit]
    return default


class WidgetScheduler:
    """Per-key refresh loop for widget tiles. One task per widget key;
    each task renders (off-thread, since widgets may do HTTP) and uploads
    on its `refresh` cadence. Cancelled when the page changes or the daemon
    exits."""

    def __init__(self, deck: "Deck") -> None:
        self.deck = deck
        self._tasks: dict[tuple[int, int], asyncio.Task] = {}

    def start(self, position: tuple[int, int], spec: dict[str, Any]) -> None:
        self.cancel(position)
        self._tasks[position] = asyncio.create_task(self._loop(position, spec))

    def cancel(self, position: tuple[int, int]) -> None:
        task = self._tasks.pop(position, None)
        if task and not task.done():
            task.cancel()

    def cancel_all(self) -> None:
        for task in self._tasks.values():
            if not task.done():
                task.cancel()
        self._tasks.clear()

    async def _loop(self, position: tuple[int, int], spec: dict[str, Any]) -> None:
        wtype = spec.get("type")
        if not wtype:
            return
        params = {k: v for k, v in spec.items() if k not in ("type", "refresh")}
        interval = parse_duration(spec.get("refresh"), default=60.0)
        row, col = position
        try:
            while True:
                loop = asyncio.get_running_loop()
                try:
                    image = await loop.run_in_executor(
                        None, lambda: render_widget(wtype, params)
                    )
                except Exception:
                    log.exception("widget %r render failed at %s", wtype, position)
                else:
                    self.deck.upload_key(row, col, image)
                await asyncio.sleep(interval)
        except asyncio.CancelledError:
            return


class AnimationScheduler:
    """Runs per-key animation loops. One task per animated key; each task
    cycles through pre-rendered frames and uploads them respecting the
    frame delay. Cancelled when the page changes or the daemon exits."""

    def __init__(self, deck: "Deck") -> None:
        self.deck = deck
        self._tasks: dict[tuple[int, int], asyncio.Task] = {}

    def start(self, row: int, col: int, frames: list[tuple[bytes, int]]) -> None:
        self.cancel(row, col)
        if len(frames) < 2:
            return
        self._tasks[(row, col)] = asyncio.create_task(self._loop(row, col, frames))

    def cancel(self, row: int, col: int) -> None:
        task = self._tasks.pop((row, col), None)
        if task and not task.done():
            task.cancel()

    def cancel_all(self) -> None:
        for task in self._tasks.values():
            if not task.done():
                task.cancel()
        self._tasks.clear()

    async def _loop(self, row: int, col: int, frames: list[tuple[bytes, int]]) -> None:
        try:
            i = 0
            while True:
                jpeg, delay_ms = frames[i % len(frames)]
                self.deck.upload_key(row, col, jpeg)
                await asyncio.sleep(delay_ms / 1000.0)
                i += 1
        except asyncio.CancelledError:
            return


_DISCONNECT_ERRNOS = {errno.ENODEV, errno.ENXIO, errno.ESHUTDOWN, errno.EIO, errno.EBADF}


# --- device wrapper ------------------------------------------------------


class Deck:
    """Runtime owning one connected Stream Deck-class device."""

    def __init__(self, config: Config) -> None:
        self.config = config
        self.hid: USBHID | None = None
        self.device: Device | None = None
        self._pages: list[Page] = []
        self._page_index: int = 0
        self._history: list[int] = []
        self._brightness: int = 75
        self._frames_cache: dict[tuple[str | None, str | None], KeyFrames] = {}
        self.animations = AnimationScheduler(self)
        self.widgets = WidgetScheduler(self)
        self.binds: BindManager | None = None
        # Modal overlay state — set by the `mode` action and cleared by
        # `exit_mode`, by timeout, or by any non-mode navigation.
        self._mode_anchor: int | None = None
        self._mode_exit_on_action: bool = True
        self._mode_timeout_task: asyncio.Task | None = None
        self._mode_timeout: float = 0.0

    # -- discovery / lifecycle --------------------------------------------

    def open(self) -> bool:
        import time as _time
        for info in find_devices(supported_vendor_ids()):
            cls = find_for(info.vendor_id, info.product_id)
            if cls is None:
                continue
            device = cls()
            hid = USBHID(info)
            try:
                hid.open()
            except PermissionError:
                log.warning("permission denied for %s", info.devfs_path)
                continue
            except OSError as exc:
                log.warning("could not open %s: %s", info.devfs_path, exc)
                continue
            try:
                hid.send_feature(device.reset_report())
            except OSError as exc:
                log.debug("reset probe failed on %s: %s", info.devfs_path, exc)
                hid.close()
                continue
            # Give the device a moment to recover from reset before we start
            # hammering it with image uploads.
            _time.sleep(0.15)
            self.hid = hid
            self.device = device
            log.info(
                "opened %s (%04x:%04x) at %s",
                device.NAME, info.vendor_id, info.product_id, info.devfs_path,
            )
            return True
        return False

    def close(self) -> None:
        self.animations.cancel_all()
        self.widgets.cancel_all()
        if self.hid:
            self.hid.close()
            self.hid = None
        self.device = None

    # -- device primitives ------------------------------------------------

    def set_brightness(self, level: int) -> None:
        level = max(0, min(100, int(level)))
        self._brightness = level
        if self.hid is None or self.device is None:
            return
        try:
            self.hid.send_feature(self.device.brightness_report(level))
        except OSError as exc:
            log.warning("brightness write failed: %s", exc)

    def adjust_brightness(self, delta: int | None = None, set_to: int | None = None) -> None:
        if set_to is not None:
            self.set_brightness(set_to)
        elif delta is not None:
            self.set_brightness(self._brightness + delta)

    def upload_key(self, row: int, col: int, image: bytes) -> None:
        if self.hid is None or self.device is None:
            return
        for report in self.device.key_image_reports(row, col, image):
            try:
                self.hid.write(report)
            except OSError as exc:
                log.warning("key upload failed: %s", exc)
                return

    def upload_touchscreen(self, image: bytes) -> None:
        if self.hid is None or self.device is None:
            return
        ts = self.device.CAPABILITIES.touchscreen
        if ts is None:
            return
        tw, th = ts
        for report in self.device.touchscreen_image_reports(0, 0, tw, th, image):
            try:
                self.hid.write(report)
            except OSError as exc:
                log.warning("touchscreen upload failed: %s", exc)
                return

    def upload_touchscreen_zone(self, zone_index: int, image: bytes,
                                num_zones: int = 4) -> None:
        """Upload a single dial zone; cheaper than re-uploading the whole
        strip for a per-dial state change."""
        if self.hid is None or self.device is None:
            return
        ts = self.device.CAPABILITIES.touchscreen
        if ts is None:
            return
        tw, th = ts
        zone_width = tw // num_zones
        x = zone_index * zone_width
        for report in self.device.touchscreen_image_reports(x, 0, zone_width, th, image):
            try:
                self.hid.write(report)
            except OSError as exc:
                log.warning("touchscreen zone upload failed: %s", exc)
                return

    # -- pages & navigation ----------------------------------------------

    def set_pages(self, pages: list[Page]) -> None:
        self._pages = pages
        self._history = []

    def current_page(self) -> Page | None:
        if not self._pages:
            return None
        return self._pages[self._page_index]

    def find_page(self, page_id: Any) -> int | None:
        target = str(page_id)
        for i, p in enumerate(self._pages):
            if str(p.id) == target:
                return i
        return None

    def _get_frames(self, icon: str | None, label: str | None) -> KeyFrames:
        cache_key = (icon, label)
        frames = self._frames_cache.get(cache_key)
        if frames is None:
            icon_path = resolve_icon(icon, self.config.config_dir) if icon else None
            frames = compose_key(icon_path, label=label)
            self._frames_cache[cache_key] = frames
        return frames

    def _render_dynamic(self, icon: str | None, label: str | None,
                        bar_pct: float | None, bar_color: str,
                        extras: dict[str, Any]) -> KeyFrames:
        """Bypass the frame cache for any bind-driven dynamic render
        (bar / tint / bg_color). Floats and free-form colors would
        explode cache keys; the JPEGs are cheap to recompute on each
        state change."""
        icon_path = resolve_icon(icon, self.config.config_dir) if icon else None
        # Tinted bind tiles (HA-light style) read better with the label
        # centered over the icon than as a tiny bottom caption.
        label_position = "center" if extras.get("tint") else "bottom"
        return compose_key(
            icon_path,
            label=label,
            bar_pct=bar_pct,
            bar_color=bar_color,
            bg_color=extras.get("bg_color", "#000000"),
            tint=extras.get("tint"),
            label_position=label_position,
        )

    def _effective(self, key: KeyConfig) -> tuple[str | None, str | None]:
        if self.binds is not None:
            return self.binds.effective(self._page_index, key)
        return key.icon, key.label

    def _effective_bar(self, key: KeyConfig) -> tuple[float | None, str]:
        if self.binds is not None:
            return self.binds.effective_bar(self._page_index, key)
        return None, "#4ea1ff"

    def _effective_extras(self, key: KeyConfig) -> dict[str, Any]:
        if self.binds is not None:
            return self.binds.effective_extras(self._page_index, key)
        return {}

    def _render_key(self, key: KeyConfig) -> None:
        row, col = key.position
        # A widget owns the full tile and runs its own refresh loop;
        # cancel any animation for this key and hand off to the scheduler.
        if key.widget:
            self.animations.cancel(row, col)
            self.widgets.start(key.position, key.widget)
            return
        self.animations.cancel(row, col)
        self.widgets.cancel(key.position)
        icon, label = self._effective(key)
        bar_pct, bar_color = self._effective_bar(key)
        extras = self._effective_extras(key)
        if bar_pct is not None or extras:
            kf = self._render_dynamic(icon, label, bar_pct, bar_color, extras)
            self.upload_key(row, col, kf.first)
            return
        kf = self._get_frames(icon, label)
        if kf.is_animated:
            self.upload_key(row, col, kf.first)
            self.animations.start(row, col, kf.frames)
        else:
            self.upload_key(row, col, kf.first)

    def redraw_dial_at(self, page_idx: int, dial_index: int,
                       icon: str | None, label: str | None) -> None:
        """Repaint just one 200x100 dial zone (icon + label) when a bound
        dial's value changes. Skips the full 800x100 re-render and
        re-upload — protocol supports partial regions, so a per-dial
        update only sends ~25% of the bytes."""
        if page_idx != self._page_index:
            return
        page = self.current_page()
        if page is None:
            return
        dial = next((d for d in page.dials if d.index == dial_index), None)
        if dial is None:
            return
        # Pull effective overrides through the bind manager so we honour
        # both the live `icon` arg and any static fallback on the dial.
        eff_icon = icon if icon is not None else dial.icon
        eff_label = label if label is not None else dial.label
        wallpaper = None
        if page.touchscreen_wallpaper:
            wallpaper = _resolve_wallpaper(page.touchscreen_wallpaper, self.config.config_dir)
        icon_path = resolve_icon(eff_icon, self.config.config_dir) if eff_icon else None
        try:
            image = compose_touchscreen_zone(
                wallpaper, dial_index, num_dials=4,
                icon_path=icon_path, label=eff_label,
            )
        except Exception:
            log.exception("touchscreen zone render failed")
            return
        self.upload_touchscreen_zone(dial_index, image)

    def redraw_key_at(self, page_idx: int, position: tuple[int, int],
                      icon: str | None, label: str | None) -> None:
        """Single-key redraw triggered by a state change. No-op if the page
        isn't currently active (BindManager already filters but we double-
        check to stay defensive against races)."""
        if page_idx != self._page_index or not self._pages:
            return
        page = self._pages[page_idx]
        key = next((k for k in page.keys if k.position == position), None)
        if key is None or key.widget is not None:
            return
        icon = icon if icon is not None else key.icon
        label = label if label is not None else key.label
        bar_pct, bar_color = self._effective_bar(key)
        extras = self._effective_extras(key)
        row, col = position
        self.animations.cancel(row, col)
        if bar_pct is not None or extras:
            kf = self._render_dynamic(icon, label, bar_pct, bar_color, extras)
            self.upload_key(row, col, kf.first)
            return
        kf = self._get_frames(icon, label)
        if kf.is_animated:
            self.upload_key(row, col, kf.first)
            self.animations.start(row, col, kf.frames)
        else:
            self.upload_key(row, col, kf.first)

    def render_page(self, page: Page) -> None:
        # Stop previous page's animations + widget refreshers so they don't
        # overwrite new keys.
        self.animations.cancel_all()
        self.widgets.cancel_all()
        self.set_brightness(page.brightness)
        if self.binds is not None:
            self.binds.set_active_page(self._page_index)
        for key in page.keys:
            self._render_key(key)
        self._render_touchscreen()

    def _render_touchscreen(self) -> None:
        page = self.current_page()
        if page is None:
            return
        try:
            image = render_touchscreen(
                page, self.config.config_dir, binds=self.binds, page_idx=self._page_index,
            )
        except Exception:
            log.exception("touchscreen render failed")
            return
        self.upload_touchscreen(image)

    def change_page(self, page_id: Any) -> None:
        """Jump to a page without pushing history (flat switch)."""
        idx = self.find_page(page_id)
        if idx is None:
            log.warning("unknown page: %s", page_id)
            return
        if idx == self._page_index:
            return
        self._page_index = idx
        self._history = []
        self._clear_mode()
        self._activate()

    # -- mode (modal overlay page) ---------------------------------------

    def enter_mode(self, page_id: Any, timeout: float = 0.0,
                   exit_on_action: bool = True) -> None:
        """Switch to a modal page. The original page is remembered as the
        anchor and `exit_mode` returns there. If already in a mode, the
        anchor is preserved (modes don't nest — the new page replaces the
        current modal layer)."""
        idx = self.find_page(page_id)
        if idx is None:
            log.warning("unknown mode page: %s", page_id)
            return
        if self._mode_anchor is None:
            self._mode_anchor = self._page_index
        self._mode_exit_on_action = exit_on_action
        self._mode_timeout = float(timeout)
        if idx != self._page_index:
            self._page_index = idx
            self._activate()
        self._restart_mode_timer()

    def exit_mode(self) -> None:
        if self._mode_anchor is None:
            return
        anchor = self._mode_anchor
        self._clear_mode()
        if anchor != self._page_index and 0 <= anchor < len(self._pages):
            self._page_index = anchor
            self._activate()

    def in_mode(self) -> bool:
        return self._mode_anchor is not None

    def mode_exit_on_action(self) -> bool:
        return self._mode_anchor is not None and self._mode_exit_on_action

    def restart_mode_timer_on_input(self) -> None:
        """Reset the inactivity timer when any input event lands while in
        a mode. Called from the event loop on every key/dial/touch event."""
        if self._mode_anchor is not None and self._mode_timeout > 0:
            self._restart_mode_timer()

    def _restart_mode_timer(self) -> None:
        if self._mode_timeout_task is not None:
            self._mode_timeout_task.cancel()
            self._mode_timeout_task = None
        if self._mode_timeout <= 0:
            return
        self._mode_timeout_task = asyncio.create_task(self._mode_timeout_loop())

    async def _mode_timeout_loop(self) -> None:
        try:
            await asyncio.sleep(self._mode_timeout)
        except asyncio.CancelledError:
            return
        log.info("mode: idle timeout — exiting")
        self.exit_mode()

    def _clear_mode(self) -> None:
        self._mode_anchor = None
        self._mode_exit_on_action = True
        self._mode_timeout = 0.0
        if self._mode_timeout_task is not None:
            self._mode_timeout_task.cancel()
            self._mode_timeout_task = None

    def open_folder(self, page_id: Any) -> None:
        """Push current page onto history and descend into the target."""
        idx = self.find_page(page_id)
        if idx is None:
            log.warning("unknown folder: %s", page_id)
            return
        if idx == self._page_index:
            return
        self._clear_mode()
        self._history.append(self._page_index)
        self._page_index = idx
        self._activate()

    def go_back(self) -> None:
        """Pop the last pushed page."""
        if not self._history:
            log.debug("back: history empty")
            return
        self._clear_mode()
        self._page_index = self._history.pop()
        self._activate()

    def step_page(self, delta: int, wrap: bool = True) -> None:
        if not self._pages:
            return
        n = len(self._pages)
        new = self._page_index + delta
        if wrap:
            new %= n
        else:
            new = max(0, min(n - 1, new))
        if new == self._page_index:
            return
        self._page_index = new
        self._history = []
        self._clear_mode()
        self._activate()

    def _activate(self) -> None:
        page = self._pages[self._page_index]
        log.info("switching to page %s (%s)", page.id, page.name)
        if self.binds is not None:
            self.binds.set_active_page(self._page_index)
        self.render_page(page)

    # -- input ------------------------------------------------------------

    def read_events(self) -> list[KeyState | DialState | TouchEvent]:
        if self.hid is None or self.device is None:
            return []
        try:
            # Input report 0x01 is 512 bytes per the device descriptor.
            data = self.hid.read(512, timeout_ms=5)
        except OSError as exc:
            if exc.errno in _DISCONNECT_ERRNOS:
                log.warning("device disconnected (errno=%s)", exc.errno)
                self._handle_disconnect()
            else:
                log.warning("hid read error: %s", exc)
            return []
        if not data:
            return []
        return self.device.parse_input(data)

    def _handle_disconnect(self) -> None:
        """Tear down the HID side without touching pages/binds: the
        supervisor in event_loop will keep trying to reopen, and once it
        succeeds we re-render the current page from the existing state
        cache so the deck immediately shows live data again."""
        self.animations.cancel_all()
        self.widgets.cancel_all()
        if self.hid:
            try:
                self.hid.close()
            except Exception:
                pass
            self.hid = None

    def try_reopen(self) -> bool:
        """Best-effort device reopen. Returns True if a deck is now claimed."""
        if self.hid is not None:
            return True
        return self.open()


# --- dispatcher ----------------------------------------------------------


async def run_sequence(actions: list[dict], ctx: dict[str, Any]) -> None:
    """Run a list of action specs sequentially."""
    for spec in actions:
        atype = spec.get("type")
        if not atype:
            continue
        params = {k: v for k, v in spec.items() if k != "type"}
        try:
            action = get_action(atype, params)
        except (ValueError, TypeError) as exc:
            log.warning("bad action %r: %s", atype, exc)
            continue
        log.info("firing action: %s %s", atype, params)
        try:
            await action.execute(ctx)
        except Exception:
            log.exception("action %s failed", atype)


def fire(actions: list[dict], ctx: dict[str, Any]) -> asyncio.Task | None:
    """Spawn a sequence as a background task. Returns the task (or None if no-op)."""
    if not actions:
        return None
    return asyncio.create_task(run_sequence(actions, ctx))


# --- event loop ----------------------------------------------------------


async def event_loop(
    deck: Deck,
    ctx: dict[str, Any],
    stop: asyncio.Event,
    hotplug: HotplugMonitor | None = None,
    reload_event: asyncio.Event | None = None,
    on_reload: Any = None,
) -> None:
    key_pressed: dict[tuple[int, int], bool] = {}
    hold_timers: dict[tuple[int, int], asyncio.Task] = {}
    hold_consumed: dict[tuple[int, int], bool] = {}
    dial_pressed: dict[int, bool] = {}

    def _cancel_timer(pos: tuple[int, int]) -> None:
        t = hold_timers.pop(pos, None)
        if t and not t.done():
            t.cancel()

    next_reopen_at = 0.0
    reopen_backoff = 1.0

    # When udev is available, polling cadence relaxes (we'll be woken by
    # the kernel on actual hotplug); without it, 1s → 30s exponential
    # backoff covers the recovery cases.
    using_udev = hotplug is not None and hotplug.available
    polling_floor = 1.0 if using_udev else 1.0
    wake_event: asyncio.Event | None = None
    if using_udev and hotplug is not None:
        wake_event = hotplug.attach_loop(asyncio.get_running_loop())

    while not stop.is_set():
        # Honour SIGHUP-driven config reload at the top of each iteration
        # so it interleaves cleanly with hotplug + read paths.
        if reload_event is not None and reload_event.is_set():
            reload_event.clear()
            log.info("SIGHUP: reloading config")
            if on_reload is not None:
                try:
                    await on_reload()
                except Exception:
                    log.exception("config reload raised")

        # Drain any udev events from this iteration — `add` triggers an
        # immediate reopen attempt, `remove` tears down the HID side
        # (some platforms don't surface ENODEV on read for a while).
        if hotplug is not None:
            while True:
                action = hotplug.pending()
                if action is None:
                    break
                if action == "remove" and deck.hid is not None:
                    log.info("udev: device removed — tearing down")
                    deck._handle_disconnect()
                elif action == "add":
                    next_reopen_at = 0.0  # try right now
                    reopen_backoff = polling_floor

        # Hotplug supervisor: if the device is gone, retry open(). With
        # udev we mostly idle and react to events; without it, exponential
        # backoff up to 30s keeps trying.
        if deck.hid is None:
            now = time.monotonic()
            if now >= next_reopen_at:
                if deck.try_reopen():
                    log.info("device reconnected — repainting")
                    page = deck.current_page()
                    if page is not None:
                        deck.render_page(page)
                    reopen_backoff = polling_floor
                else:
                    if using_udev:
                        reopen_backoff = 30.0  # idle until udev wakes us
                    else:
                        reopen_backoff = min(reopen_backoff * 2, 30.0)
                next_reopen_at = time.monotonic() + reopen_backoff
            # Sleep until either: stop, a hotplug event (udev wake), or
            # the next polling deadline. The wait waker is short enough
            # to keep polling-mode responsive; with udev we mostly idle.
            sleep_for = 0.5 if not using_udev else max(0.05, next_reopen_at - time.monotonic())
            waiters: list[asyncio.Task] = [asyncio.create_task(stop.wait())]
            if wake_event is not None:
                waiters.append(asyncio.create_task(wake_event.wait()))
            try:
                done, pending = await asyncio.wait(
                    waiters, timeout=sleep_for, return_when=asyncio.FIRST_COMPLETED,
                )
                for w in pending:
                    w.cancel()
            except asyncio.CancelledError:
                for w in waiters:
                    w.cancel()
                raise
            continue

        events = deck.read_events()
        if not events:
            try:
                await asyncio.wait_for(stop.wait(), timeout=0.02)
            except asyncio.TimeoutError:
                pass
            continue

        page = deck.current_page()
        if page is None:
            continue

        for event in events:
            log.info("event: %r", event)
            # Any input keeps the mode timer alive; we exit on inactivity,
            # not on activity.
            deck.restart_mode_timer_on_input()
            if isinstance(event, KeyState):
                pos = (event.row, event.col)
                key = next((k for k in page.keys if k.position == pos), None)
                was = key_pressed.get(pos, False)

                if event.pressed and not was:
                    key_pressed[pos] = True
                    hold_consumed[pos] = False
                    if key is None:
                        continue
                    if key.hold_actions:
                        # short + hold configured — wait on release or timer
                        hold_timers[pos] = asyncio.create_task(
                            _hold_timer(key, pos, ctx, hold_consumed)
                        )
                    else:
                        # no hold configured — fire on press
                        fire(key.actions, ctx)
                        _maybe_exit_mode(deck, key.actions)

                elif not event.pressed and was:
                    key_pressed[pos] = False
                    _cancel_timer(pos)
                    if key and key.hold_actions and not hold_consumed.get(pos, False):
                        # short tap — run normal actions on release
                        fire(key.actions, ctx)
                        _maybe_exit_mode(deck, key.actions)
                    hold_consumed.pop(pos, None)

            elif isinstance(event, DialState):
                dial = next((d for d in page.dials if d.index == event.index), None)
                if dial is None:
                    continue
                if event.rotation > 0:
                    for _ in range(event.rotation):
                        fire(dial.rotate_cw, ctx)
                elif event.rotation < 0:
                    for _ in range(-event.rotation):
                        fire(dial.rotate_ccw, ctx)
                else:
                    was = dial_pressed.get(event.index, False)
                    if event.pressed and not was:
                        fire(dial.press, ctx)
                        _maybe_exit_mode(deck, dial.press)
                    dial_pressed[event.index] = event.pressed

            elif isinstance(event, TouchEvent):
                # Map the x coordinate to one of the dial zones. A short
                # or long tap fires the dial's `press` actions.
                if deck.device is None:
                    continue
                ts = deck.device.CAPABILITIES.touchscreen
                dials = deck.device.CAPABILITIES.dials
                if ts is None or dials <= 0:
                    continue
                zone_width = ts[0] // dials
                zone = min(event.x // zone_width, dials - 1)
                dial = next((d for d in page.dials if d.index == zone), None)
                if dial is None:
                    continue
                if event.kind in ("short", "long"):
                    fire(dial.press, ctx)


def _maybe_exit_mode(deck: "Deck", actions: list[dict]) -> None:
    """If we're in a modal page and `exit_on_action` is set, hop back to
    the anchor after firing — unless the action sequence itself is a
    `mode` / `exit_mode` (those manage the modal layer themselves)."""
    if not deck.mode_exit_on_action():
        return
    for spec in actions:
        if spec.get("type") in ("mode", "exit_mode"):
            return
    deck.exit_mode()


async def _hold_timer(
    key: KeyConfig,
    pos: tuple[int, int],
    ctx: dict[str, Any],
    hold_consumed: dict[tuple[int, int], bool],
) -> None:
    try:
        await asyncio.sleep(key.hold_ms / 1000.0)
    except asyncio.CancelledError:
        return
    hold_consumed[pos] = True
    await run_sequence(key.hold_actions, ctx)
    deck = ctx.get("deck")
    if deck is not None:
        _maybe_exit_mode(deck, key.hold_actions)


# --- main ----------------------------------------------------------------


def _wire_managers(
    deck: "Deck",
    sources: dict[str, Source],
    pages: list[Page],
    triggers: list,
    ctx: dict[str, Any],
) -> tuple[BindManager, TriggerManager]:
    """Build BindManager + TriggerManager and install them against the
    given sources. Caller is responsible for clearing source listeners
    before this if it's a reload."""
    binds = BindManager(
        sources,
        redraw_key=deck.redraw_key_at,
        redraw_dial=deck.redraw_dial_at,
        fire=lambda actions: fire(actions, ctx),
    )
    binds.install(pages)
    deck.binds = binds

    trig_mgr = TriggerManager(sources, fire=lambda actions: fire(actions, ctx))
    trig_mgr.install(triggers)

    return binds, trig_mgr


async def _connect_new_sources(specs: list[dict[str, Any]],
                               existing: dict[str, Source]) -> dict[str, Source]:
    """Build + connect any source whose name is not already in `existing`.
    Returns the merged dict."""
    out = dict(existing)
    for spec in specs:
        name = spec.get("name") or spec.get("type") or ""
        if name in out:
            continue
        try:
            src = make_source(spec)
        except ValueError as exc:
            log.warning("source %r skipped: %s", name, exc)
            continue
        if hasattr(src, "fetch_states"):
            src.on_connected(src.fetch_states)
        try:
            await src.connect()
        except Exception:
            log.exception("source %r connect failed", src.name)
        out[src.name] = src
    return out


async def reload_config(
    deck: "Deck",
    sources: dict[str, Source],
    ctx: dict[str, Any],
) -> tuple[list[Page], dict[str, Source]] | None:
    """Re-read config from disk, swap pages + sources + bindings + triggers.

    Returns (pages, sources) on success or None on failure (caller keeps
    the previous state so the deck stays usable). Source diff is by name
    only: matching names keep their existing connection (no churn); names
    that vanished are closed; names that appeared are connected.
    """
    try:
        config = Config.load()
    except (FileNotFoundError, Exception) as exc:
        log.error("config reload failed: %s — keeping previous state", exc)
        return None

    pages = load_pages(config)
    if not pages:
        log.error("reloaded config has no pages — keeping previous state")
        return None

    # Source diff
    new_specs = config.sources()
    new_names = {s.get("name") or s.get("type") or "" for s in new_specs}
    removed = [name for name in sources if name not in new_names]
    for name in removed:
        log.info("source %r removed by reload — closing", name)
        try:
            await sources[name].close()
        except Exception:
            log.exception("source %r close failed", name)
        sources.pop(name, None)

    sources = await _connect_new_sources(new_specs, sources)
    # Drop any per-source listeners installed by the previous BindManager /
    # TriggerManager so the new ones don't double-subscribe.
    for src in sources.values():
        src.clear_listeners()
        if hasattr(src, "fetch_states"):
            src.on_connected(src.fetch_states)
            # Trigger an immediate snapshot so bound keys repaint right after
            # reload (since we've just dropped subscribers, there's nothing
            # listening yet — but install below registers them, then we
            # invoke fetch_states explicitly).
    ctx["sources"] = sources
    ctx["ha_client"] = sources.get("ha")

    triggers = parse_triggers(config.triggers())
    _wire_managers(deck, sources, pages, triggers, ctx)

    # Try to keep the user on the same page (by id); else fall back to first.
    prev_page = deck.current_page()
    deck.set_pages(pages)
    new_idx = None
    if prev_page is not None:
        new_idx = deck.find_page(prev_page.id)
    deck._page_index = new_idx if new_idx is not None else 0
    if deck.hid is not None:
        deck.render_page(deck.current_page() or pages[0])

    # Push fresh HA snapshots so binds repaint with current values.
    for src in sources.values():
        if hasattr(src, "fetch_states") and getattr(src, "connected", False):
            try:
                await src.fetch_states()
            except Exception:
                log.exception("source %r fetch_states after reload failed", src.name)

    log.info("config reloaded — %d pages, %d sources, %d triggers",
             len(pages), len(sources), len(triggers))
    return pages, sources


async def main() -> None:
    try:
        config = Config.load()
    except FileNotFoundError:
        log.error("no config file found — create ~/.config/decd/config.yaml")
        sys.exit(1)

    log.info("decd starting")

    pages = load_pages(config)
    if not pages:
        log.error("config has no pages")
        sys.exit(1)

    deck = Deck(config)
    deck.set_pages(pages)
    if not deck.open():
        log.warning("no Stream Deck found at startup — will retry on hotplug")

    # Build (but don't yet connect) sources; we want bindings installed and
    # the active page rendered *before* connect() so the first batch of
    # state events from `fetch_states` lands on a fully-wired manager.
    sources: dict[str, Source] = {}
    for spec in config.sources():
        try:
            src = make_source(spec)
        except ValueError as exc:
            log.warning("source %r skipped: %s", spec.get("name"), exc)
            continue
        # HA-typed sources fetch a full state snapshot on every (re)connect
        # so bound keys reflect authoritative current state, not whatever
        # was cached before the disconnect.
        if hasattr(src, "fetch_states"):
            src.on_connected(src.fetch_states)
        sources[src.name] = src
    if not sources:
        log.info("no external sources configured")

    stop = asyncio.Event()
    reload_event = asyncio.Event()

    ctx: dict[str, Any] = {
        "sources": sources,
        # Backward-compat shim: actions written before the source abstraction
        # read ctx["ha_client"]. New actions should use ctx["sources"]["ha"].
        "ha_client": sources.get("ha"),
        "deck": deck,
    }

    triggers = parse_triggers(config.triggers())
    _wire_managers(deck, sources, pages, triggers, ctx)

    # Initial render uses static icons (and any state already cached, which
    # will be empty). Once sources connect, fetch_states fires per-entity
    # change events and the bound keys repaint with the live values.
    if deck.hid is not None:
        deck.render_page(pages[0])

    for src in sources.values():
        try:
            await src.connect()
        except Exception:
            log.exception("source %r connect failed", src.name)

    loop = asyncio.get_running_loop()

    def _shutdown(sig: int) -> None:
        log.info("received signal %s, shutting down", sig)
        stop.set()

    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, lambda s=sig: _shutdown(s))
    loop.add_signal_handler(signal.SIGHUP, reload_event.set)

    hotplug = HotplugMonitor()
    if hotplug.available:
        log.info("hotplug: udev event monitor active")
    else:
        log.info("hotplug: polling mode (install pyudev for event-driven hotplug)")

    async def on_reload() -> None:
        nonlocal pages, sources
        result = await reload_config(deck, sources, ctx)
        if result is not None:
            pages, sources = result

    log.info("decd running (%d pages, %d triggers)", len(pages), len(triggers))
    try:
        await event_loop(deck, ctx, stop, hotplug=hotplug,
                         reload_event=reload_event, on_reload=on_reload)
    finally:
        log.info("shutting down")
        hotplug.stop()
        for src in sources.values():
            try:
                await src.close()
            except Exception:
                log.exception("error closing source %r", src.name)
        deck.close()


if __name__ == "__main__":
    asyncio.run(main())
