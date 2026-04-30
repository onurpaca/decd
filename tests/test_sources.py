"""Tests for HA + generic websocket sources against an in-process fake server."""

from __future__ import annotations

import asyncio
import json

import pytest
import websockets

import decd.sources as sources_pkg
from decd.sources.home_assistant import HomeAssistantSource
from decd.sources.websocket import WebSocketSource


@pytest.fixture(autouse=True)
def _fast_first_connect(monkeypatch):
    """Speed up the test suite: don't wait the default 10s for first connect."""
    monkeypatch.setattr(sources_pkg, "_FIRST_CONNECT_TIMEOUT", 1.0)


# --- Generic websocket source ------------------------------------------

@pytest.mark.asyncio
async def test_generic_ws_connects_and_sends():
    received = []

    async def server(ws):
        async for msg in ws:
            received.append(msg)

    srv = await websockets.serve(server, "127.0.0.1", 0)
    port = srv.sockets[0].getsockname()[1]
    src = WebSocketSource(url=f"ws://127.0.0.1:{port}", auth="none")
    src.name = "t"
    try:
        await src.connect()
        await src.send({"hello": "world"})
        await asyncio.sleep(0.1)
        assert received == ['{"hello": "world"}']
    finally:
        await src.close()
        srv.close()
        await srv.wait_closed()


@pytest.mark.asyncio
async def test_generic_ws_reconnects():
    n_connects = 0

    async def server(ws):
        nonlocal n_connects
        n_connects += 1
        async for _ in ws:
            pass

    srv = await websockets.serve(server, "127.0.0.1", 0)
    port = srv.sockets[0].getsockname()[1]
    src = WebSocketSource(url=f"ws://127.0.0.1:{port}", auth="none")
    src.name = "t"
    try:
        await src.connect()
        await src.send("hi")
        # Force-close server-side
        await src._ws.close(code=1011)
        # Wait for reconnect (initial backoff = 1s)
        for _ in range(40):
            if src.connected:
                break
            await asyncio.sleep(0.1)
        assert src.connected
        assert n_connects >= 2
    finally:
        await src.close()
        srv.close()
        await srv.wait_closed()


@pytest.mark.asyncio
async def test_generic_ws_dispatches_messages():
    async def server(ws):
        await ws.send("hello")
        async for _ in ws:
            pass

    srv = await websockets.serve(server, "127.0.0.1", 0)
    port = srv.sockets[0].getsockname()[1]
    src = WebSocketSource(url=f"ws://127.0.0.1:{port}", auth="none")
    src.name = "t"
    received = []
    src.on_message(lambda m: received.append(m))
    try:
        await src.connect()
        await asyncio.sleep(0.1)
        assert "hello" in received
    finally:
        await src.close()
        srv.close()
        await srv.wait_closed()


# --- HA source ----------------------------------------------------------

class _FakeHA:
    """Fixture that runs an in-process HA-like WS endpoint."""
    def __init__(self):
        self.subscriptions: list[str] = []
        self.last_state = "off"
        self.calls: list[dict] = []

    async def handler(self, ws):
        await ws.send(json.dumps({"type": "auth_required"}))
        auth = json.loads(await ws.recv())
        if auth.get("access_token") != "token":
            await ws.send(json.dumps({"type": "auth_invalid"}))
            return
        await ws.send(json.dumps({"type": "auth_ok"}))
        async for raw in ws:
            msg = json.loads(raw)
            mid = msg.get("id")
            t = msg.get("type")
            if t == "subscribe_events":
                self.subscriptions.append(msg.get("event_type"))
                await ws.send(json.dumps({"id": mid, "type": "result", "success": True}))
            elif t == "get_states":
                await ws.send(json.dumps({
                    "id": mid, "type": "result", "success": True,
                    "result": [{"entity_id": "light.x", "state": self.last_state}],
                }))
            elif t == "call_service":
                self.calls.append(msg)
                await ws.send(json.dumps({"id": mid, "type": "result", "success": True}))


@pytest.mark.asyncio
async def test_ha_auth_and_subscribe():
    fake = _FakeHA()
    srv = await websockets.serve(fake.handler, "127.0.0.1", 0)
    port = srv.sockets[0].getsockname()[1]
    src = HomeAssistantSource(url=f"ws://127.0.0.1:{port}", token="token")
    src.name = "ha"
    try:
        await src.connect()
        # subscribe message is sent inside _open() but the server may not
        # have processed it yet by the time connect() returns; give it a beat
        for _ in range(20):
            if "state_changed" in fake.subscriptions:
                break
            await asyncio.sleep(0.05)
        assert "state_changed" in fake.subscriptions
    finally:
        await src.close()
        srv.close()
        await srv.wait_closed()


@pytest.mark.asyncio
async def test_ha_fetch_states_populates_cache_and_notifies():
    fake = _FakeHA()
    srv = await websockets.serve(fake.handler, "127.0.0.1", 0)
    port = srv.sockets[0].getsockname()[1]
    src = HomeAssistantSource(url=f"ws://127.0.0.1:{port}", token="token")
    src.name = "ha"
    received = []
    src.on_state_change(lambda e, s: received.append((e, s)))
    try:
        await src.connect()
        await src.fetch_states()
        assert src.get_state("light.x") == {"entity_id": "light.x", "state": "off"}
        assert any(r[0] == "light.x" for r in received)
    finally:
        await src.close()
        srv.close()
        await srv.wait_closed()


@pytest.mark.asyncio
async def test_ha_call_service_targets_entity_id():
    fake = _FakeHA()
    srv = await websockets.serve(fake.handler, "127.0.0.1", 0)
    port = srv.sockets[0].getsockname()[1]
    src = HomeAssistantSource(url=f"ws://127.0.0.1:{port}", token="token")
    src.name = "ha"
    try:
        await src.connect()
        await src.call_service("light", "toggle", {"entity_id": "light.x"})
        await asyncio.sleep(0.05)
        assert any(c["service"] == "toggle" for c in fake.calls)
        call = fake.calls[-1]
        assert call["target"] == {"entity_id": "light.x"}
    finally:
        await src.close()
        srv.close()
        await srv.wait_closed()


@pytest.mark.asyncio
async def test_ha_on_event_resubscribes_on_reconnect():
    fake = _FakeHA()
    srv = await websockets.serve(fake.handler, "127.0.0.1", 0)
    port = srv.sockets[0].getsockname()[1]
    src = HomeAssistantSource(url=f"ws://127.0.0.1:{port}", token="token")
    src.name = "ha"
    src.on_event("automation_triggered", lambda ev: None)
    try:
        await src.connect()
        await asyncio.sleep(0.1)
        assert "automation_triggered" in fake.subscriptions
        # Force reconnect
        fake.subscriptions.clear()
        await src._ws.close(code=1011)
        for _ in range(40):
            if src.connected:
                break
            await asyncio.sleep(0.1)
        await asyncio.sleep(0.2)
        assert "automation_triggered" in fake.subscriptions
    finally:
        await src.close()
        srv.close()
        await srv.wait_closed()


@pytest.mark.asyncio
async def test_clear_listeners_drops_all():
    fake = _FakeHA()
    srv = await websockets.serve(fake.handler, "127.0.0.1", 0)
    port = srv.sockets[0].getsockname()[1]
    src = HomeAssistantSource(url=f"ws://127.0.0.1:{port}", token="token")
    src.name = "ha"
    src.on_state_change(lambda e, s: None)
    src.on_event("foo", lambda e: None)
    src.clear_listeners()
    assert src._subscribers == []
    assert src._event_subs == {}
    srv.close()
    await srv.wait_closed()
