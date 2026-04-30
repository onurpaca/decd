# Design

## Goals

- Linux-only initially, but HID layer abstracted so Windows/macOS backends can slot in later without core rewrite.
- Config-driven, declarative. No GUI. No plugin system. Monolithic daemon.
- Target hardware: Elgato Stream Deck Plus first. Other Elgato models (Mini, MK.2, XL, Neo, Pedal) via per-model protocol files.
- Fast cold start. Responsive key press → action dispatch (the StreamController 47s page load was the trigger for building this).
- systemd user service lifecycle.

## Non-goals

- Cross-device protocols (Loupedeck, Mirabox etc.) — out of scope for v1, can be added later via the HID abstraction.
- GUI editor. Users edit YAML directly.
- Plugin/extension system. All actions live in-tree.
- Windows/macOS support in v1 (but the seam is there).

## Tech stack

| Concern | Choice | Rationale |
|---|---|---|
| Language | Python 3.14 | Fedora default, strong libs, async native. C++ rejected — overkill, harder distribution. |
| Image rendering | Pillow | libpng/libjpeg/freetype bindings, stable, standard. Only used for widgets (clock, weather). User-provided assets don't need rendering. |
| Config format | YAML | Human-writable, comments, multiline. `PyYAML` dep. |
| HA WebSocket | `websockets` library | RFC 6455 handled, async-native, small surface. No reason to reinvent. |
| HID | Direct `/dev/hidraw*` via stdlib | No hidapi/libusb dep. Kernel HID driver handles USB. Abstraction layer allows Win/Mac later. |
| Event loop | `asyncio` (stdlib) | HID read loop + HA WebSocket + action dispatch all async. |
| Lifecycle | systemd user service | Standard Linux pattern. Env vars via `EnvironmentFile=`. |

**Rejected:** `python-elgato-streamdeck` (wraps hidapi, adds a dependency for what is ultimately file I/O on `/dev/hidraw*`). We write the HID layer ourselves.

## Architecture

```
decd/
  __main__.py            # Entry point
  config.py              # YAML load + validation
  daemon.py              # asyncio event loop, lifecycle
  renderer.py            # Pillow: compose icons + labels + widgets
  ha_client.py           # websockets client, entity state cache, call_service
  hid/
    backend.py           # Abstract HID interface (the Win/Mac seam)
    linux.py             # /dev/hidraw* discovery + read/write
  device/
    stream_deck_plus.py  # Protocol: image chunking, event parse, brightness, reset
    # Later: stream_deck_mk2.py, stream_deck_xl.py, ...
  actions/
    shell.py             # subprocess.run
    ha.py                # ha_toggle
    ha_service.py        # ha_service
    change_page.py       # page switching
    dbus.py              # subprocess dbus-send
    hotkey.py            # xdotool key
    volume.py            # amixer
    brightness.py         # xbacklight
    screenshot.py        # gnome-screenshot
  widgets/
    clock.py             # Pillow time render
    weather.py           # HTTP weather fetch + render
```

## Hardware: Stream Deck Plus

- 8 keys arranged 4×2 — each renders a 120×120 JPEG.
- Touchscreen strip — 800×100 pixels.
- 4 dials with rotate (CW/CCW) and press events.
- Events delivered as HID reports on `/dev/hidraw*`.
- Images uploaded chunked over HID writes.

`python-elgato-streamdeck` source was studied to understand the protocol — we're reimplementing it, not wrapping.

## udev

Non-root access to `/dev/hidraw*` requires a udev rule:

```
SUBSYSTEM=="hidraw", ATTRS{idVendor}=="0fd9", MODE="0660", GROUP="plugdev"
```

User needs to be in `plugdev` group. Rule shipped in `packaging/udev/70-decd.rules`.

## HA integration

- Entity state reflected via pre-rendered `icon_on` / `icon_off` in config per-key. No runtime theming.
- Token never in config — env var `HA_TOKEN`, supplied by systemd `EnvironmentFile=`.
- State change → websocket message → matching keys re-rendered and uploaded.

## Widgets

- Pillow-based, lazy-imported (only loaded if a widget is configured).
- Clock: text render at interval.
- Weather: fetch + composite. Dependency on `httpx` or stdlib `urllib` — decide when implementing.
- Widgets render to the same 120×120 JPEG surface as static icons.

## Distribution

- PyPI package `decd` (namespace confirmed free as of 2026-04-21).
- Installed as `pipx install decd` or system package later.
- systemd user unit file in `packaging/systemd/decd.service`.
- udev rule in `packaging/udev/70-decd.rules`.
