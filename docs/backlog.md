# Backlog

## Completed

- [x] **Config format**: YAML ✓
- [x] **Config structure**: multi-file per page ✓
- [x] **HA token**: env var + `EnvironmentFile=` ✓
- [x] **Key position format**: array `[row, col]` ✓
- [x] **Action types for v1**: all implemented ✓
- [x] **HID layer**: `/dev/hidraw*` discovery + read/write ✓
- [x] **Device protocol**: Stream Deck Plus parsing ✓
- [x] **Config loader**: YAML schema + validation ✓
- [x] **Renderer**: Pillow icon composer ✓
- [x] **Action dispatch**: `shell`, `change_page`, `dbus`, `hotkey`, `volume`, `brightness`, `screenshot`, `ha_toggle`, `ha_service` ✓
- [x] **HA client**: WebSocket + call_service ✓
- [x] **Widgets**: clock, weather ✓
- [x] **Setup script**: udev + plugdev group ✓
- [x] **Icons/wallpapers**: imported from StreamController ✓

## Testing Required

- [ ] Permission setup (`scripts/setup.sh` + logout/login)
- [ ] Device discovery and HID communication
- [ ] Key press → action dispatch
- [ ] HA entity state → icon swap (icon_on/icon_off)
- [ ] Dial events (rotate + press)
- [ ] Touchscreen wallpaper

## Known Issues

- All `/dev/hidraw*` devices are `root:root 0600` — needs udev rule + `plugdev` group
- `ha_toggle` action currently executes HA call via WebSocket, not via `HAClient.call_service`

## Later / Deferred

- Additional Stream Deck models (Mini, MK.2, XL, Neo, Pedal)
- Windows HID backend (`hid/windows.py`)
- macOS HID backend (`hid/macos.py`)
- Non-Elgato devices (Loupedeck etc.)
- Hot config reload (SIGHUP) vs restart-to-apply
- `icon_on`/`icon_off` for entity state reflection
- Widget HTTP backend decision (httpx vs urllib)

## Initial Milestones

1. [x] HID layer: `/dev/hidraw*` open/read/write, hotplug detection
2. [x] Device protocol: Stream Deck Plus — enumerate, reset, brightness, upload test image, read key events
3. [x] Config loader: YAML schema + validation
4. [x] Renderer: compose icon + label into 120×120 JPEG via Pillow
5. [x] Action dispatch: all v1 actions implemented
6. [x] HA client: websockets connect, auth, entity state cache, subscribe to state_changed
7. [x] HA actions: `ha_toggle`, `ha_service`
8. [ ] State reflection: entity state → icon_on/icon_off swap → re-upload
9. [ ] Widgets: clock, then weather
10. [ ] Touchscreen + dials (Stream Deck Plus-specific)
11. [ ] systemd unit + udev rule + packaging
12. [ ] Testing with real device

## Reference Projects

- `python-elgato-streamdeck` — HID protocol reference
- StreamController — what we're replacing; its HA backend race condition was the trigger
- streamdeck-ui, OpenDeck, streamduck — alternatives, all shipped GUI or plugins
