# Architecture

decd is layered as **USB I/O → device protocol → daemon logic**, plus a
side-car HA WebSocket client and a Pillow-based renderer. Everything below
the daemon is plain Python (stdlib + `ctypes`) — no libusb, no hidapi.

## Entry point and runtime flow

`pyproject.toml` exposes one console script:

```toml
[project.scripts]
decd = "decd.__main__:main"
```

`decd/__main__.py` is a 14-line shim — it just calls
`asyncio.run(daemon.main())`. The actual startup sequence lives in
`decd/daemon.py:main()`:

1. `Config.load()` — read `~/.config/decd/config.yaml` (+ optional
   `~/.config/decd/env`).
2. `load_pages(config)` — translate page dicts into `Page` / `KeyConfig` /
   `DialConfig` dataclasses. Note: config positions are written as
   `[x, y] = [col, row]` and converted to internal `(row, col)` here; the
   active `Device` class turns `(row, col)` into a wire-level key index.
3. `Deck.open()` — iterate `find_devices(supported_vendor_ids())`, resolve
   the matching `Device` subclass via the registry, open the first
   handle we can claim, send a reset feature report, sleep 150ms.
4. (optional) `HAClient.connect()` if `ha.url` and `HA_TOKEN` are present.
5. `deck.render_page(pages[0])` — push initial frames + touchscreen.
6. Install SIGTERM/SIGINT handlers that set an `asyncio.Event`.
7. `await event_loop(deck, ctx, stop)` — the runtime.

`event_loop` polls `deck.read_events()` every ~20 ms, dispatches each
parsed event, and starts action sequences as background tasks via `fire()`.
Long-press is handled with per-key `_hold_timer` tasks.

## Module map

```
decd/
├── __main__.py             # console script: asyncio.run(daemon.main())
├── __init__.py             # __version__ = "0.1.0"
├── config.py               # YAML + env loader, resolve_icon()
├── daemon.py               # main(), event_loop(), StreamDeckPlus,
│                           # AnimationScheduler, fire/run_sequence
├── ha_client.py            # Home Assistant WebSocket client
├── renderer.py             # Pillow → key images + 800×100 touchscreen,
│                           # KeyFrames (animated GIF/APNG/WebP)
├── device/
│   └── stream_deck_plus.py # HID report parser, image-upload chunker,
│                           # brightness/reset feature reports
├── hid/
│   ├── usbdevfs.py         # USB I/O via /dev/bus/usb + libc.ioctl
│   ├── backend.py          # tiny abstract backend used by usbdevfs
│   └── linux.py            # legacy hidraw path (unused, kept for probe)
├── actions/
│   ├── __init__.py         # Action base, @register_action, auto-import
│   ├── _run.py             # subprocess helper
│   └── *.py                # 21 built-in actions (see below)
├── widgets/
│   ├── clock.py            # stub: current time on a key
│   └── weather.py          # stub: weather icon + temp
└── assets/
    ├── config.example.yaml
    ├── icons/              # ~85 bundled icons (audio, ha, proxmox, …)
    └── wallpapers/         # touchscreen wallpapers
```

### `decd/__main__.py`
Console-script entry point. `asyncio.run(daemon.main())`. Nothing else.

### `decd/daemon.py`
The big module — ~600 lines. Owns:
- **Dataclasses**: `KeyConfig`, `DialConfig`, `Page`.
- **`StreamDeckPlus`**: lifecycle (`open`/`close`), `set_brightness`,
  `upload_key`, `upload_touchscreen`, `render_page`, page navigation
  (`change_page`, `open_folder`, `go_back`, `step_page`) with a history
  stack, and a `_frames_cache` keyed on `(icon, label)`.
- **`AnimationScheduler`**: one `asyncio.Task` per animated key; each task
  cycles through pre-rendered JPEG frames at the GIF's per-frame delay.
  `cancel_all()` runs on every page switch.
- **`event_loop`**: dispatches `KeyState` / `DialState` / `TouchEvent`.
  - Keys: short tap fires `actions`; if `hold_actions` is set, a
    `_hold_timer` task races with release — long press fires `hold_actions`,
    short release falls through to `actions`.
  - Dials: rotation fires `rotate_cw` / `rotate_ccw` once per click;
    press fires the dial's `actions`.
  - Touch: `zone = min(event.x // (TOUCH_WIDTH // 4), 3)` maps the x
    coordinate to one of the four 200 px dial zones; short or long tap
    fires that dial's `actions`.
- **`fire(actions, ctx)`**: spawns a sequence as a background task so the
  event loop never blocks on a slow action.

### `decd/config.py`
Resolves `~/.config/decd/config.yaml`, parses `~/.config/decd/env` (chmod
600 recommended), and provides `resolve_icon()` with the fallback chain
`config_dir → bundled assets → bundled assets/icons`.

### `decd/device/`
Device abstraction. `base.py` defines the `Device` ABC, the
`Capabilities` dataclass (rows, cols, key_size, dials, touchscreen),
the `KeyState` / `DialState` / `TouchEvent` event types, and the
registry (`register`, `find_for`, `supported_vendor_ids`,
`supported_devices`).

Each device module subclasses `Device`, sets `NAME`, `VID`, `PIDS`,
`CAPABILITIES`, and implements the protocol bits — `parse_input`,
`key_image_reports`, `touchscreen_image_reports` (optional),
`brightness_report`, `reset_report`. Currently:
- `stream_deck_plus.StreamDeckPlus` — 4×2 keys, 4 dials, 800×100
  touchscreen. Touch x/y at offset 2/4 (an early off-by-one bug — bytes
  1/3 are the subtype/state). Image reports are 1024 bytes; touchscreen
  header is `<BBHHHHBHHB` (16 bytes); brightness / reset use 32-byte HID
  feature reports.

### `decd/hid/usbdevfs.py`
The whole reason this project doesn't depend on libusb.
`find_devices(vendor_ids)` walks `/sys/bus/usb/devices` looking for any
`idVendor` in the given set (the daemon passes
`supported_vendor_ids()` from the device registry). `USBHID` opens
`/dev/bus/usb/NNN/MMM` and drives it through a small set of ioctls via
`libc.ioctl` (we use ctypes because `fcntl.ioctl` truncates pointer args
to 32 bits):

| ioctl | Used for |
|---|---|
| `USBDEVFS_RESET` | clear stuck state from a previous owner (StreamController etc.) |
| `USBDEVFS_DISCONNECT` | detach kernel `hid-generic` from the interface |
| `USBDEVFS_CLAIMINTERFACE` | exclusive ownership while running |
| `USBDEVFS_BULK` | synchronous interrupt I/O for reports |
| `USBDEVFS_CONTROL` (`HIDIOCSFEATURE`) | brightness / reset feature reports |
| `RELEASEINTERFACE` / `CONNECT` | clean handover back to the kernel on close |

`hid/linux.py` is the original hidraw path that didn't work for Stream Deck
Plus's 1024-byte output reports — kept around as a reference for the
hidraw approach.

### `decd/renderer.py`
Pillow composition.
- `compose_key(icon_path, label)` → `KeyFrames`. For static icons, one
  72×72 (or whatever the device key size is) JPEG. For GIF / APNG /
  animated WebP, it walks `ImageSequence` and emits `(jpeg_bytes,
  delay_ms)` tuples; the daemon uses the `is_animated` property to decide
  whether to start an animation task.
- `compose_touchscreen(wallpaper, dials)` builds the 800×100 image with
  per-dial 200×100 segments (icon + label).

### `decd/actions/__init__.py`
- `Action` async base class (`async def execute(self, ctx)`).
- `@register_action("name")` populates `_ACTION_REGISTRY`.
- The bottom of the file imports every action module so the decorators
  fire on package import — without this, actions would silently disappear.

### Built-in actions (21)

| Action | What it does |
|---|---|
| `shell` | `subprocess.Popen` (no shell escape — uses argv list when given) |
| `delay` | `asyncio.sleep` between sequence steps |
| `change_page` | flat page switch, no history |
| `folder` | push current page, descend into target |
| `back` | pop history |
| `next_page` / `previous_page` | linear navigation, optional `wrap` |
| `set_deck_brightness` | absolute brightness (0–100) |
| `brightness` | screen backlight via `brightnessctl` / `light` |
| `volume` | `wpctl` (PipeWire) → `pactl` → `amixer` fallback |
| `mute_mic` | toggle source mute |
| `media` | `playerctl` play / pause / next / prev |
| `hotkey` | `xdotool` / `wtype` / `ydotool` |
| `text` | type a string via the same chain |
| `url` / `open` | `xdg-open` |
| `dbus` | `gdbus call …` |
| `screenshot` | `grim` / `gnome-screenshot` / `scrot` |
| `system` | `lock` / `sleep` / `logoff` / `shutdown` / `reboot` via `loginctl` / `systemctl` |
| `ha_toggle` | HA `toggle` on a single entity |
| `ha_service` | arbitrary HA service call |

### `decd/ha_client.py`
WebSocket client. Handles the `auth_required → auth_ok` handshake,
exposes `call_service(domain, service, target=…, data=…)`,
`subscribe_state_changed()`, and an internal id counter.

### `decd/widgets/`
Stubs (`clock.py`, `weather.py`) — not wired into the config loader yet.

## Repo layout

```
.
├── decd/                   # the package (above)
├── docs/
│   ├── architecture.md     # this file
│   ├── design.md           # rationale, in/out of scope
│   └── backlog.md          # roadmap + known issues
├── packaging/
│   ├── systemd/decd.service
│   └── udev/70-decd.rules
├── scripts/
│   ├── setup.sh            # idempotent: plugdev + udev install
│   └── probe_device.py     # low-level USB probe / debug tool
├── .github/
│   ├── workflows/ci.yml    # pip-audit gate + build/install smoke
│   └── dependabot.yml      # weekly pip + actions updates
├── pyproject.toml          # hatchling, deps: pyyaml + pillow + websockets
├── uv.lock
├── LICENSE                 # MIT
└── README.md
```

## Dependencies

Runtime:

- **`pyyaml`** — config parsing
- **`pillow`** — key/touchscreen rendering, animated frame extraction
- **`websockets`** — Home Assistant client

Everything else (`asyncio`, `ctypes`, `struct`, `signal`, `subprocess`,
`pathlib`) is stdlib. Python 3.14+.

External userspace tools used by actions are all looked up at fire time
and degrade gracefully if missing — `wpctl`, `pactl`, `amixer`,
`playerctl`, `xdotool`, `wtype`, `ydotool`, `xdg-open`, `loginctl`,
`systemctl`, `brightnessctl`, `light`, `grim`, `scrot`, `gnome-screenshot`,
`gdbus`.

## Permissions

`/dev/bus/usb/*` defaults to `root:root 0660`. Two paths:

1. **Production**: `scripts/setup.sh` installs `packaging/udev/70-decd.rules`
   (`SUBSYSTEM=="usb", ATTRS{idVendor}=="0fd9", MODE="0660", GROUP="plugdev",
   TAG+="uaccess"`) and adds the user to `plugdev`. Logout/login once.
2. **Development**: `sudo decd` (forwarding `XDG_RUNTIME_DIR` so PipeWire
   actions still work).

While decd runs it holds a `USBDEVFS_DISCONNECT` against the interface, so
no other Stream Deck program (Elgato under Wine, StreamController, …) can
claim the device at the same time.

## Data flow (one line)

USB ioctl → `USBHID.read()` → `parse_hid_report()` → `event_loop` →
`KeyConfig` / `DialConfig` lookup → `fire()` → action task (HA / shell /
nav) → `StreamDeckPlus.render_page()` → `renderer.compose_*` →
`key_image_reports()` → `USBHID.write()` → device.

## Config schema

```yaml
device:
  brightness: 0-100              # default brightness

ha:                              # optional
  url: str                       # wss://… /api/websocket
  token_env: HA_TOKEN            # name of env var holding the long-lived token

pages:
  - name: str
    id: str | int                # used by folder/change_page targets
    brightness: 0-100            # per-page override
    touchscreen:                 # optional
      wallpaper: str             # path or bundled assets/wallpapers/<name>
    keys:
      - position: [x, y]         # [col 0-3, row 0-1]
        icon: str                # path or bundled assets/icons/<name>
        label: str               # optional
        hold_ms: 500             # long-press threshold
        actions:                 # short-press sequence
          - type: str
            ...
        hold:                    # optional long-press sequence
          - type: str
            ...
    dials:
      - index: 0-3
        icon: str
        label: str
        actions: [...]           # press
        rotate_cw: [...]
        rotate_ccw: [...]
```
