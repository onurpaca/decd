"""Tests for the HTTP polling source."""

from __future__ import annotations

import asyncio
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

import decd.sources as sources_pkg
from decd.sources.http_poll import HTTPPollSource, _parse_interval


# --- pure helpers --------------------------------------------------------

def test_parse_interval_strings():
    assert _parse_interval("30s") == 30.0
    assert _parse_interval("5m") == 300.0
    assert _parse_interval("1h") == 3600.0
    assert _parse_interval(45) == 45.0
    assert _parse_interval("garbage") == 60.0
    assert _parse_interval(None) == 60.0


# --- live HTTP test ------------------------------------------------------

@pytest.fixture(autouse=True)
def _fast_first_connect(monkeypatch):
    monkeypatch.setattr(sources_pkg, "_FIRST_CONNECT_TIMEOUT", 1.0)


class _StaticHandler(BaseHTTPRequestHandler):
    body = b'{"value": 1}'
    auth_header_seen: list[str] = []

    def do_GET(self):
        type(self).auth_header_seen.append(self.headers.get("Authorization", ""))
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(type(self).body)))
        self.end_headers()
        self.wfile.write(type(self).body)

    def log_message(self, *a, **k):  # silence
        pass


def _start_server() -> tuple[HTTPServer, int, threading.Thread]:
    srv = HTTPServer(("127.0.0.1", 0), _StaticHandler)
    port = srv.server_address[1]
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    return srv, port, th


@pytest.mark.asyncio
async def test_http_poll_first_fetch_delivers_to_subscribers():
    _StaticHandler.auth_header_seen = []
    _StaticHandler.body = b'{"v": 42}'
    srv, port, th = _start_server()
    try:
        src = HTTPPollSource(url=f"http://127.0.0.1:{port}/", interval=10.0)
        src.name = "p"
        received = []
        src.on_message(lambda m: received.append(m))
        await src.connect()
        # _open() did the first fetch and dispatched
        assert any('"v": 42' in r for r in received)
    finally:
        await src.close()
        srv.shutdown()
        srv.server_close()


@pytest.mark.asyncio
async def test_http_poll_repeats_at_interval():
    _StaticHandler.body = b'{"v": 1}'
    srv, port, th = _start_server()
    try:
        src = HTTPPollSource(url=f"http://127.0.0.1:{port}/", interval=0.2)
        src.name = "p"
        received = []
        src.on_message(lambda m: received.append(m))
        await src.connect()
        # Wait for ~3 polls
        await asyncio.sleep(0.7)
        # Initial + ~3 ticks → at least 3 messages
        assert len(received) >= 3, received
    finally:
        await src.close()
        srv.shutdown()
        srv.server_close()


@pytest.mark.asyncio
async def test_http_poll_bearer_auth_header():
    _StaticHandler.auth_header_seen = []
    _StaticHandler.body = b"{}"
    srv, port, th = _start_server()
    try:
        src = HTTPPollSource(
            url=f"http://127.0.0.1:{port}/", interval=10.0,
            token="secret", auth="bearer",
        )
        src.name = "p"
        await src.connect()
        await asyncio.sleep(0.05)
        assert "Bearer secret" in _StaticHandler.auth_header_seen
    finally:
        await src.close()
        srv.shutdown()
        srv.server_close()


@pytest.mark.asyncio
async def test_http_poll_fails_first_connect_when_unreachable():
    """First fetch failure should not crash; supervisor handles retry."""
    src = HTTPPollSource(
        url="http://127.0.0.1:1/never-listening", interval=10.0, timeout=0.2,
    )
    src.name = "p"
    await src.connect()
    # connect() returns; supervisor logs warning and retries in background.
    # We just need to confirm it didn't raise.
    await src.close()
