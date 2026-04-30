#!/usr/bin/env python3
"""Minimal isolated probe to debug Stream Deck Plus over USBDEVFS.

Run as root:
    sudo .venv/bin/python scripts/probe_device.py
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from decd.hid.usbdevfs import find_devices, USBHID
from decd.device import find_for, supported_vendor_ids


# 120x120 black JPEG, copied verbatim from python-elgato-streamdeck so we
# can rule out our own JPEG encoder as the cause of any failure.
BLANK_KEY_JPEG = bytes([
    0xff, 0xd8, 0xff, 0xe0, 0x00, 0x10, 0x4a, 0x46, 0x49, 0x46, 0x00,
    0x01, 0x01, 0x00, 0x00, 0x01, 0x00, 0x01, 0x00, 0x00, 0xff, 0xdb,
    0x00, 0x43, 0x00, 0x08, 0x06, 0x06, 0x07, 0x06, 0x05, 0x08, 0x07,
    0x07, 0x07, 0x09, 0x09, 0x08, 0x0a, 0x0c, 0x14, 0x0d, 0x0c, 0x0b,
    0x0b, 0x0c, 0x19, 0x12, 0x13, 0x0f, 0x14, 0x1d, 0x1a, 0x1f, 0x1e,
    0x1d, 0x1a, 0x1c, 0x1c, 0x20, 0x24, 0x2e, 0x27, 0x20, 0x22, 0x2c,
    0x23, 0x1c, 0x1c, 0x28, 0x37, 0x29, 0x2c, 0x30, 0x31, 0x34, 0x34,
    0x34, 0x1f, 0x27, 0x39, 0x3d, 0x38, 0x32, 0x3c, 0x2e, 0x33, 0x34,
    0x32, 0xff, 0xc0, 0x00, 0x11, 0x08, 0x00, 0x78, 0x00, 0x78, 0x03,
    0x01, 0x22, 0x00, 0x02, 0x11, 0x01, 0x03, 0x11, 0x01, 0xff, 0xda,
    0x00, 0x0c, 0x03, 0x01, 0x00, 0x02, 0x11, 0x03, 0x11, 0x00, 0x3f,
    0x00, 0xfb, 0xff, 0xd9,
])


def test_write(label, hid, payload, **kwargs):
    print(f"  [{label}] writing {len(payload)} bytes ... ", end="", flush=True)
    t0 = time.monotonic()
    try:
        hid.write(payload, **kwargs)
        dt = (time.monotonic() - t0) * 1000
        print(f"OK ({dt:.1f}ms)")
        return True
    except OSError as exc:
        dt = (time.monotonic() - t0) * 1000
        print(f"FAILED after {dt:.1f}ms — {exc}")
        return False


def main():
    print("\n--- discover ---")
    infos = list(find_devices(supported_vendor_ids()))
    if not infos:
        print("no supported devices found")
        return 1
    info = infos[0]
    print(f"  {info}")
    cls = find_for(info.vendor_id, info.product_id)
    if cls is None:
        print(f"  no device class registered for {info.vendor_id:04x}:{info.product_id:04x}")
        return 1
    device = cls()
    print(f"  matched device class: {device.NAME}")

    # Variant 1: open with USB reset
    print("\n--- variant 1: open with USBDEVFS_RESET ---")
    hid = USBHID(info)
    hid.open(reset=True)
    print(f"  opened, claimed iface {info.interface}")

    try:
        print("  send_feature(reset HID)")
        hid.send_feature(device.reset_report())
        print("  send_feature(brightness=50)")
        hid.send_feature(device.brightness_report(50))
        time.sleep(0.2)

        reports = device.key_image_reports(0, 0, BLANK_KEY_JPEG)
        print(f"  prepared {len(reports)} key-image chunk(s)")

        # try a few variants
        ok1 = test_write("plain", hid, reports[0], timeout_ms=2000)
        if not ok1:
            ok2 = test_write("zero_packet", hid, reports[0], timeout_ms=2000, zero_packet=True)
        if not ok1:
            # try a small write — maybe just MPS-sized fails, smaller works
            small = reports[0][:64]
            ok3 = test_write("small=64B", hid, small, timeout_ms=2000)

    finally:
        print("  close")
        hid.close()

    # Variant 2: same again, no reset (in case reset itself broke things)
    print("\n--- variant 2: open without USBDEVFS_RESET ---")
    hid = USBHID(info)
    hid.open(reset=False)
    print(f"  opened, claimed iface {info.interface}")

    try:
        hid.send_feature(make_reset_report())
        time.sleep(0.2)

        reports = key_image_reports(0, BLANK_KEY_JPEG)
        test_write("plain", hid, reports[0], timeout_ms=2000)
    finally:
        hid.close()

    return 0


if __name__ == "__main__":
    sys.exit(main())
