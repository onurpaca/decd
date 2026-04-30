"""USBDEVFS-based HID backend.

The kernel `hid-generic` driver does not correctly deliver the 1024-byte
output reports that Stream Deck Plus expects — writes via /dev/hidrawN time
out. The official vendor tooling works around this by using libusb to detach
the kernel driver and drive the endpoints with its own URBs.

This module does the same thing via the kernel's USBDEVFS ioctl interface
(/dev/bus/usb/NNN/MMM) using only stdlib + ctypes — no libusb / hidapi
dependency required.

We use the async URB API (SUBMITURB / REAPURB) so we can pin the transfer
type to INTERRUPT. USBDEVFS_BULK pins the pipe to BULK and some devices
reject the resulting transfers on an interrupt endpoint.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import errno
import os
import select
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator


# fcntl.ioctl truncates its integer arg to 32 bits, which breaks any ioctl
# that expects a 64-bit pointer as the arg (USBDEVFS_DISCARDURB,
# USBDEVFS_REAPURB, SUBMITURB, etc.). Call libc.ioctl directly via ctypes so
# the full pointer round-trips through the kernel.
_libc = ctypes.CDLL(ctypes.util.find_library("c") or "libc.so.6", use_errno=True)
_libc.ioctl.restype = ctypes.c_int
# Variadic; let ctypes infer from call site — don't set argtypes.


def _ioctl(fd: int, request: int, arg: int = 0) -> int:
    ret = _libc.ioctl(ctypes.c_int(fd), ctypes.c_ulong(request), ctypes.c_void_p(arg))
    if ret < 0:
        err = ctypes.get_errno()
        raise OSError(err, os.strerror(err))
    return ret


# --- ioctl number builder (see <asm-generic/ioctl.h>) ---------------------

_IOC_NRSHIFT = 0
_IOC_TYPESHIFT = _IOC_NRSHIFT + 8
_IOC_SIZESHIFT = _IOC_TYPESHIFT + 8
_IOC_DIRSHIFT = _IOC_SIZESHIFT + 14

_IOC_NONE = 0
_IOC_WRITE = 1
_IOC_READ = 2


def _IOC(direction: int, typ: int, nr: int, size: int) -> int:
    return (
        (direction << _IOC_DIRSHIFT)
        | (typ << _IOC_TYPESHIFT)
        | (nr << _IOC_NRSHIFT)
        | (size << _IOC_SIZESHIFT)
    )


def _IO(typ: int, nr: int) -> int:
    return _IOC(_IOC_NONE, typ, nr, 0)


def _IOR(typ: int, nr: int, size: int) -> int:
    return _IOC(_IOC_READ, typ, nr, size)


def _IOW(typ: int, nr: int, size: int) -> int:
    return _IOC(_IOC_WRITE, typ, nr, size)


def _IOWR(typ: int, nr: int, size: int) -> int:
    return _IOC(_IOC_READ | _IOC_WRITE, typ, nr, size)


# --- USBDEVFS structures (see <linux/usbdevice_fs.h>) --------------------


class _CtrlTransfer(ctypes.Structure):
    _fields_ = [
        ("bRequestType", ctypes.c_uint8),
        ("bRequest", ctypes.c_uint8),
        ("wValue", ctypes.c_uint16),
        ("wIndex", ctypes.c_uint16),
        ("wLength", ctypes.c_uint16),
        ("timeout", ctypes.c_uint32),
        ("data", ctypes.c_void_p),
    ]


class _BulkTransfer(ctypes.Structure):
    _fields_ = [
        ("ep", ctypes.c_uint32),
        ("len", ctypes.c_uint32),
        ("timeout", ctypes.c_uint32),
        ("data", ctypes.c_void_p),
    ]


class _Urb(ctypes.Structure):
    _fields_ = [
        ("type", ctypes.c_uint8),
        ("endpoint", ctypes.c_uint8),
        ("status", ctypes.c_int32),
        ("flags", ctypes.c_uint32),
        ("buffer", ctypes.c_void_p),
        ("buffer_length", ctypes.c_int32),
        ("actual_length", ctypes.c_int32),
        ("start_frame", ctypes.c_int32),
        ("number_of_packets", ctypes.c_int32),
        ("error_count", ctypes.c_int32),
        ("signr", ctypes.c_uint32),
        ("usercontext", ctypes.c_void_p),
    ]


class _UsbdevfsIoctl(ctypes.Structure):
    _fields_ = [
        ("ifno", ctypes.c_int32),
        ("ioctl_code", ctypes.c_int32),
        ("data", ctypes.c_void_p),
    ]


class _SetInterface(ctypes.Structure):
    _fields_ = [
        ("interface", ctypes.c_uint),
        ("altsetting", ctypes.c_uint),
    ]


USBDEVFS_CONTROL = _IOWR(ord("U"), 0, ctypes.sizeof(_CtrlTransfer))
USBDEVFS_BULK = _IOWR(ord("U"), 2, ctypes.sizeof(_BulkTransfer))
USBDEVFS_SETINTERFACE = _IOR(ord("U"), 4, ctypes.sizeof(_SetInterface))
USBDEVFS_CLAIMINTERFACE = _IOR(ord("U"), 15, ctypes.sizeof(ctypes.c_uint))
USBDEVFS_RELEASEINTERFACE = _IOR(ord("U"), 16, ctypes.sizeof(ctypes.c_uint))
USBDEVFS_IOCTL = _IOWR(ord("U"), 18, ctypes.sizeof(_UsbdevfsIoctl))
USBDEVFS_RESET = _IO(ord("U"), 20)
USBDEVFS_CLEAR_HALT = _IOR(ord("U"), 21, ctypes.sizeof(ctypes.c_uint))
USBDEVFS_SUBMITURB = _IOR(ord("U"), 10, ctypes.sizeof(_Urb))
USBDEVFS_DISCARDURB = _IO(ord("U"), 11)
USBDEVFS_REAPURB = _IOW(ord("U"), 12, ctypes.sizeof(ctypes.c_void_p))
USBDEVFS_REAPURBNDELAY = _IOW(ord("U"), 13, ctypes.sizeof(ctypes.c_void_p))

# URB transfer types
URB_TYPE_ISO = 0
URB_TYPE_INTERRUPT = 1
URB_TYPE_CONTROL = 2
URB_TYPE_BULK = 3

# URB flags
USBDEVFS_URB_SHORT_NOT_OK = 0x01
USBDEVFS_URB_ISO_ASAP = 0x02
USBDEVFS_URB_ZERO_PACKET = 0x40

# Control transfer request flags (bmRequestType)
_USB_DIR_IN = 0x80
_USB_DIR_OUT = 0x00
_USB_TYPE_CLASS = 0x20
_USB_RECIP_INTERFACE = 0x01

_HID_SET_REPORT = 0x09
_HID_GET_REPORT = 0x01
_HID_REPORT_TYPE_FEATURE = 0x03

# USBDEVFS_IOCTL payloads
_USBDEVFS_DISCONNECT = _IO(ord("U"), 22)
_USBDEVFS_CONNECT = _IO(ord("U"), 23)


# --- discovery -----------------------------------------------------------


@dataclass
class USBInfo:
    devfs_path: str
    sysfs_path: str
    vendor_id: int
    product_id: int
    interface: int
    ep_out: int
    ep_in: int
    ep_out_packet_size: int


def _read_int(path: Path, base: int = 10) -> int | None:
    try:
        return int(path.read_text().strip(), base)
    except (OSError, ValueError):
        return None


def find_devices(vendor_ids: frozenset[int] | set[int]) -> Iterator[USBInfo]:
    """Enumerate connected USB devices whose vendor ID is in `vendor_ids`."""
    root = Path("/sys/bus/usb/devices")
    if not root.exists():
        return
    for dev_dir in sorted(root.iterdir()):
        if ":" in dev_dir.name:
            continue
        vid_file = dev_dir / "idVendor"
        if not vid_file.exists():
            continue
        vid = _read_int(vid_file, 16)
        if vid not in vendor_ids:
            continue
        pid = _read_int(dev_dir / "idProduct", 16) or 0
        busnum = _read_int(dev_dir / "busnum") or 0
        devnum = _read_int(dev_dir / "devnum") or 0
        if not busnum or not devnum:
            continue
        for iface_dir in sorted(dev_dir.iterdir()):
            if not iface_dir.name.startswith(dev_dir.name + ":"):
                continue
            ifnum = _read_int(iface_dir / "bInterfaceNumber") or 0
            ep_out = None
            ep_in = None
            ep_out_mps = 0
            for ep_dir in iface_dir.glob("ep_*"):
                addr = _read_int(ep_dir / "bEndpointAddress", 16) or 0
                direction = (ep_dir / "direction").read_text().strip()
                mps = _read_int(ep_dir / "wMaxPacketSize", 16) or 0
                if direction == "out":
                    ep_out = addr
                    ep_out_mps = mps
                elif direction == "in":
                    ep_in = addr
            if ep_out is not None and ep_in is not None:
                yield USBInfo(
                    devfs_path=f"/dev/bus/usb/{busnum:03d}/{devnum:03d}",
                    sysfs_path=str(dev_dir),
                    vendor_id=vid,
                    product_id=pid,
                    interface=ifnum,
                    ep_out=ep_out,
                    ep_in=ep_in,
                    ep_out_packet_size=ep_out_mps,
                )


# --- device handle -------------------------------------------------------


class USBHID:
    """Stream Deck-style USB HID handle over USBDEVFS."""

    def __init__(self, info: USBInfo) -> None:
        self.info = info
        self._fd: int | None = None
        self._claimed = False
        self._detached = False
        self._write_buf = (ctypes.c_ubyte * 1024)()
        self._read_buf = (ctypes.c_ubyte * 1024)()
        self._ctrl_buf = (ctypes.c_ubyte * 64)()

    # ---- lifecycle -------------------------------------------------

    def open(self, reset: bool = True) -> None:
        self._fd = os.open(self.info.devfs_path, os.O_RDWR)
        try:
            if reset:
                # Full USB-level port reset. Drops any state (data toggles,
                # claimed interfaces, kernel driver bindings) and brings the
                # device back to a known-clean enumerated state.
                try:
                    _ioctl(self._fd, USBDEVFS_RESET, 0)
                except OSError:
                    pass
                # Give the kernel a moment to re-enumerate and re-bind drivers.
                import time as _time
                _time.sleep(0.4)
            self._detach_kernel_driver()
            self._claim_interface()
            self._set_interface_altsetting(self.info.interface, 0)
        except Exception:
            self.close()
            raise

    def _set_interface_altsetting(self, interface: int, altsetting: int) -> None:
        cmd = _SetInterface(interface=interface, altsetting=altsetting)
        try:
            _ioctl(self._fd, USBDEVFS_SETINTERFACE, ctypes.addressof(cmd))
        except OSError:
            pass

    def _detach_kernel_driver(self) -> None:
        cmd = _UsbdevfsIoctl(
            ifno=self.info.interface,
            ioctl_code=_USBDEVFS_DISCONNECT,
            data=None,
        )
        try:
            _ioctl(self._fd, USBDEVFS_IOCTL, ctypes.addressof(cmd))
            self._detached = True
        except OSError as exc:
            # ENODATA = no driver currently attached. Safe to ignore.
            if exc.errno != errno.ENODATA:
                raise

    def _reattach_kernel_driver(self) -> None:
        if self._fd is None or not self._detached:
            return
        cmd = _UsbdevfsIoctl(
            ifno=self.info.interface,
            ioctl_code=_USBDEVFS_CONNECT,
            data=None,
        )
        try:
            _ioctl(self._fd, USBDEVFS_IOCTL, ctypes.addressof(cmd))
        except OSError:
            pass
        self._detached = False

    def _claim_interface(self) -> None:
        ifno = ctypes.c_uint(self.info.interface)
        _ioctl(self._fd, USBDEVFS_CLAIMINTERFACE, ctypes.addressof(ifno))
        self._claimed = True

    def _release_interface(self) -> None:
        if self._fd is None or not self._claimed:
            return
        ifno = ctypes.c_uint(self.info.interface)
        try:
            _ioctl(self._fd, USBDEVFS_RELEASEINTERFACE, ctypes.addressof(ifno))
        except OSError:
            pass
        self._claimed = False

    def _clear_halt(self, endpoint: int) -> None:
        ep = ctypes.c_uint(endpoint)
        try:
            _ioctl(self._fd, USBDEVFS_CLEAR_HALT, ctypes.addressof(ep))
        except OSError:
            pass

    def close(self) -> None:
        self._release_interface()
        self._reattach_kernel_driver()
        if self._fd is not None:
            try:
                os.close(self._fd)
            except OSError:
                pass
            self._fd = None

    # ---- URB-based transfers ---------------------------------------

    def _submit_urb(self, urb: _Urb) -> None:
        _ioctl(self._fd, USBDEVFS_SUBMITURB, ctypes.addressof(urb))

    def _reap_one(self, blocking: bool) -> int:
        """Reap one completed URB. Returns the userurb (URB address) the kernel
        wrote, or 0 if nothing was ready / disconnected."""
        reaped = ctypes.c_void_p(0)
        ioc = USBDEVFS_REAPURB if blocking else USBDEVFS_REAPURBNDELAY
        try:
            _ioctl(self._fd, ioc, ctypes.addressof(reaped))
        except OSError as exc:
            if exc.errno in (errno.EAGAIN, errno.ENODEV):
                return 0
            raise
        return reaped.value or 0

    def _wait_for_completion(self, timeout_ms: int) -> bool:
        """Poll the fd until a URB completes or the timeout elapses."""
        poller = select.poll()
        poller.register(self._fd, select.POLLOUT)
        events = poller.poll(timeout_ms)
        return bool(events)

    # ---- write (interrupt OUT) -------------------------------------

    def write(self, data: bytes, timeout_ms: int = 1000, zero_packet: bool = False) -> None:
        if self._fd is None:
            raise RuntimeError("Device not open")
        length = len(data)
        if length > len(self._write_buf):
            self._write_buf = (ctypes.c_ubyte * length)()
        ctypes.memmove(self._write_buf, data, length)
        xfer = _BulkTransfer(
            ep=self.info.ep_out,
            len=length,
            timeout=timeout_ms,
            data=ctypes.addressof(self._write_buf),
        )
        _ioctl(self._fd, USBDEVFS_BULK, ctypes.addressof(xfer))

    # ---- read (interrupt IN, synchronous with timeout) -----------

    def read(self, size: int = 512, timeout_ms: int = 10) -> bytes:
        if self._fd is None:
            raise RuntimeError("Device not open")
        if size > len(self._read_buf):
            self._read_buf = (ctypes.c_ubyte * size)()
        xfer = _BulkTransfer(
            ep=self.info.ep_in,
            len=size,
            timeout=timeout_ms,
            data=ctypes.addressof(self._read_buf),
        )
        try:
            n = _ioctl(self._fd, USBDEVFS_BULK, ctypes.addressof(xfer))
        except OSError as exc:
            if exc.errno == errno.ETIMEDOUT:
                return b""
            raise
        if n <= 0:
            return b""
        return bytes(self._read_buf[:n])

    def _cancel_pending_read(self) -> None:
        # Retained as a no-op for compatibility after removing URB tracking.
        pass

    # ---- feature report via control pipe ---------------------------

    def send_feature(self, data: bytes) -> None:
        if self._fd is None:
            raise RuntimeError("Device not open")
        length = len(data)
        if length > len(self._ctrl_buf):
            self._ctrl_buf = (ctypes.c_ubyte * length)()
        ctypes.memmove(self._ctrl_buf, data, length)
        report_id = data[0] if length else 0
        xfer = _CtrlTransfer(
            bRequestType=_USB_DIR_OUT | _USB_TYPE_CLASS | _USB_RECIP_INTERFACE,
            bRequest=_HID_SET_REPORT,
            wValue=(_HID_REPORT_TYPE_FEATURE << 8) | report_id,
            wIndex=self.info.interface,
            wLength=length,
            timeout=1000,
            data=ctypes.addressof(self._ctrl_buf),
        )
        _ioctl(self._fd, USBDEVFS_CONTROL, ctypes.addressof(xfer))

    def get_feature(self, report_id: int, size: int) -> bytes:
        if self._fd is None:
            raise RuntimeError("Device not open")
        if size > len(self._ctrl_buf):
            self._ctrl_buf = (ctypes.c_ubyte * size)()
        xfer = _CtrlTransfer(
            bRequestType=_USB_DIR_IN | _USB_TYPE_CLASS | _USB_RECIP_INTERFACE,
            bRequest=_HID_GET_REPORT,
            wValue=(_HID_REPORT_TYPE_FEATURE << 8) | report_id,
            wIndex=self.info.interface,
            wLength=size,
            timeout=1000,
            data=ctypes.addressof(self._ctrl_buf),
        )
        n = _ioctl(self._fd, USBDEVFS_CONTROL, ctypes.addressof(xfer))
        if n <= 0:
            return b""
        return bytes(self._ctrl_buf[:n])

    def fileno(self) -> int | None:
        return self._fd
