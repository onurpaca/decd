"""Stream Deck Plus HID protocol."""

from __future__ import annotations

import struct

from decd.device.base import (
    Capabilities,
    Device,
    DialState,
    InputEvent,
    KeyState,
    TouchEvent,
    register,
)

_KEY_COLS = 4
_KEY_ROWS = 2
_KEY_SIZE = 120

_DIAL_COUNT = 4

_TOUCH_WIDTH = 800
_TOUCH_HEIGHT = 100

_IMAGE_REPORT_LENGTH = 1024
_IMAGE_REPORT_HEADER_LENGTH = 8
_IMAGE_REPORT_PAYLOAD_LENGTH = _IMAGE_REPORT_LENGTH - _IMAGE_REPORT_HEADER_LENGTH

_TOUCH_HEADER_LENGTH = 16
_TOUCH_PAYLOAD_LENGTH = _IMAGE_REPORT_LENGTH - _TOUCH_HEADER_LENGTH


@register
class StreamDeckPlus(Device):
    """Elgato Stream Deck Plus — 4×2 keys, 4 dials, 800×100 touchscreen."""

    NAME = "Stream Deck Plus"
    VID = 0x0FD9
    PIDS = (0x0084,)
    CAPABILITIES = Capabilities(
        rows=_KEY_ROWS,
        cols=_KEY_COLS,
        key_size=_KEY_SIZE,
        dials=_DIAL_COUNT,
        touchscreen=(_TOUCH_WIDTH, _TOUCH_HEIGHT),
    )

    # -- input ------------------------------------------------------------

    def parse_input(self, data: bytes) -> list[InputEvent]:
        if len(data) < 4:
            return []

        report_id = data[0]
        events: list[InputEvent] = []

        # 0x01 = button/dial input
        if report_id == 0x01:
            subtype = data[1]
            states = data[4:]

            if subtype == 0x00:
                # key states: one byte per key, 1 = pressed
                for i in range(min(self.CAPABILITIES.key_count, len(states))):
                    row = i // _KEY_COLS
                    col = i % _KEY_COLS
                    events.append(KeyState(row=row, col=col, pressed=states[i] == 0x01))
            elif subtype == 0x02:
                # Touch event.
                #   states[0]   kind (1=short, 2=long, 3=drag)
                #   states[2:4] x (LE u16)
                #   states[4:6] y (LE u16)
                #   states[6:8] x_end (drag only)
                #   states[8:10] y_end (drag only)
                if len(states) >= 6:
                    kind_byte = states[0]
                    x = struct.unpack_from("<H", states, 2)[0]
                    y = struct.unpack_from("<H", states, 4)[0]
                    x_end = y_end = None
                    if kind_byte == 0x01:
                        kind = "short"
                    elif kind_byte == 0x02:
                        kind = "long"
                    elif kind_byte == 0x03:
                        kind = "drag"
                        if len(states) >= 10:
                            x_end = struct.unpack_from("<H", states, 6)[0]
                            y_end = struct.unpack_from("<H", states, 8)[0]
                    else:
                        kind = "unknown"
                    events.append(TouchEvent(kind=kind, x=x, y=y, x_end=x_end, y_end=y_end))
            elif subtype == 0x03:
                # dial event
                if len(states) >= 1 + _DIAL_COUNT:
                    event_kind = states[0]
                    dial_states = states[1 : 1 + _DIAL_COUNT]
                    if event_kind == 0x00:
                        # press / release per dial (1 = pressed, 0 = released)
                        for i, v in enumerate(dial_states):
                            events.append(
                                DialState(index=i, rotation=0, pressed=v == 0x01, released=v == 0x00)
                            )
                    elif event_kind == 0x01:
                        # rotation: signed byte per dial
                        for i, v in enumerate(dial_states):
                            rot = v if v < 128 else v - 256
                            if rot != 0:
                                events.append(
                                    DialState(index=i, rotation=rot, pressed=False)
                                )

        return events

    # -- output -----------------------------------------------------------

    def key_image_reports(self, row: int, col: int, image: bytes) -> list[bytes]:
        key_index = row * _KEY_COLS + col
        reports: list[bytes] = []
        remaining = len(image)
        offset = 0
        page = 0
        while remaining > 0 or page == 0:
            chunk = image[offset : offset + _IMAGE_REPORT_PAYLOAD_LENGTH]
            is_last = remaining <= _IMAGE_REPORT_PAYLOAD_LENGTH
            header = struct.pack(
                "<BBBBHH",
                0x02,           # report id = key image
                0x07,           # subcommand = key
                key_index,
                0x01 if is_last else 0x00,
                len(chunk),
                page,
            )
            body = header + chunk
            if len(body) < _IMAGE_REPORT_LENGTH:
                body = body + bytes(_IMAGE_REPORT_LENGTH - len(body))
            reports.append(body)
            offset += len(chunk)
            remaining -= len(chunk)
            page += 1
        return reports

    def touchscreen_image_reports(
        self, x: int, y: int, width: int, height: int, image: bytes,
    ) -> list[bytes]:
        # Header (16 bytes): report=0x02, cmd=0x0C (LCD), x, y, w, h,
        # is_last, page, payload_len, padding.
        reports: list[bytes] = []
        remaining = len(image)
        offset = 0
        page = 0
        while remaining > 0:
            chunk = image[offset : offset + _TOUCH_PAYLOAD_LENGTH]
            is_last = remaining <= len(chunk)
            header = struct.pack(
                "<BBHHHHBHHB",
                0x02,
                0x0C,
                x,
                y,
                width,
                height,
                0x01 if is_last else 0x00,
                page,
                len(chunk),
                0x00,
            )
            body = header + chunk
            if len(body) < _IMAGE_REPORT_LENGTH:
                body = body + bytes(_IMAGE_REPORT_LENGTH - len(body))
            reports.append(body)
            offset += len(chunk)
            remaining -= len(chunk)
            page += 1
        return reports

    def brightness_report(self, level: int) -> bytes:
        level = max(0, min(100, int(level)))
        payload = bytearray(32)
        payload[0] = 0x03
        payload[1] = 0x08
        payload[2] = level
        return bytes(payload)

    def reset_report(self) -> bytes:
        payload = bytearray(32)
        payload[0] = 0x03
        payload[1] = 0x02
        return bytes(payload)
