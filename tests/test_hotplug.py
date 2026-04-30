"""Tests for the hotplug monitor (no real udev events involved)."""

from __future__ import annotations

import asyncio

import pytest

from decd.hotplug import HotplugMonitor


def test_hotplug_constructs_and_drains():
    m = HotplugMonitor()
    # Whether pyudev is installed or not, pending() must always be safe.
    assert m.pending() is None
    # Synthetic events drain in FIFO order
    m._queue.append("add")
    m._queue.append("remove")
    assert m.pending() == "add"
    assert m.pending() == "remove"
    assert m.pending() is None
    m.stop()


@pytest.mark.asyncio
async def test_attach_loop_returns_event_and_signal_wakes_it():
    m = HotplugMonitor()
    loop = asyncio.get_running_loop()
    wake = m.attach_loop(loop)
    assert isinstance(wake, asyncio.Event)
    assert not wake.is_set()
    # Simulate a uevent — _signal_wake should set it through call_soon_threadsafe
    m._queue.append("add")
    m._signal_wake()
    await asyncio.sleep(0.01)
    assert wake.is_set()
    # Once drained, pending() clears the wake flag so the next sleep blocks
    assert m.pending() == "add"
    assert m.pending() is None
    assert not wake.is_set()
    m.stop()
