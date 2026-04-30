"""Generic WebSocket source.

Suitable for any JSON-or-text-over-WS service. Auth modes:

- `bearer`  — `Authorization: Bearer <token>` header (default if token given)
- `header:<Name>` — `<Name>: <token>` header
- `query:<param>` — append `?<param>=<token>` to URL
- `none`    — no auth header even if token is set

`on_connect` is an optional list of payloads (dicts → JSON, or strings) that
the source sends as soon as the connection is up. Use it for `subscribe`-
style handshakes.

Incoming messages are logged at DEBUG. To react to them programmatically,
register a callback via `on_message()`.
"""

from __future__ import annotations

import json
import logging
from typing import Any, Callable
from urllib.parse import urlencode

import websockets

from decd.sources import Source, register_source

log = logging.getLogger("decd.sources.ws")


@register_source("websocket")
class WebSocketSource(Source):
    def __init__(
        self,
        url: str,
        token: str | None = None,
        auth: str = "bearer",
        on_connect: list[Any] | None = None,
    ) -> None:
        super().__init__()
        self.url = url
        self.token = token
        self.auth = auth
        self.on_connect = on_connect or []
        self._ws: Any = None
        self._subscribers: list[Callable[[str], None]] = []

    @classmethod
    def from_spec(cls, name: str, url: str, token: str | None,
                  spec: dict[str, Any]) -> "WebSocketSource":
        return cls(
            url=url,
            token=token,
            auth=str(spec.get("auth", "bearer")),
            on_connect=list(spec.get("on_connect") or []),
        )

    @property
    def connected(self) -> bool:
        return self._connected.is_set() and self._ws is not None

    def _build_connect_args(self) -> tuple[str, dict[str, str]]:
        url = self.url
        headers: dict[str, str] = {}
        if not self.token or self.auth == "none":
            return url, headers
        if self.auth == "bearer":
            headers["Authorization"] = f"Bearer {self.token}"
        elif self.auth.startswith("header:"):
            headers[self.auth.split(":", 1)[1]] = self.token
        elif self.auth.startswith("query:"):
            param = self.auth.split(":", 1)[1]
            sep = "&" if "?" in url else "?"
            url = f"{url}{sep}{urlencode({param: self.token})}"
        else:
            raise ValueError(f"unknown auth mode: {self.auth!r}")
        return url, headers

    async def _open(self) -> None:
        url, headers = self._build_connect_args()
        self._ws = await websockets.connect(
            url, additional_headers=headers or None
        )
        for msg in self.on_connect:
            await self.send(msg)

    async def _run(self) -> None:
        if self._ws is None:
            return
        async for msg in self._ws:
            text = msg if isinstance(msg, str) else msg.decode(errors="replace")
            log.debug("recv: %s", text[:200])
            for cb in self._subscribers:
                try:
                    cb(text)
                except Exception:
                    log.exception("subscriber failed")

    async def _teardown(self) -> None:
        if self._ws:
            try:
                await self._ws.close()
            except Exception:
                pass
            self._ws = None

    # -- public API --------------------------------------------------------

    def on_message(self, callback: Callable[[str], None]) -> None:
        self._subscribers.append(callback)

    def clear_listeners(self) -> None:
        super().clear_listeners()
        self._subscribers.clear()

    async def send(self, payload: dict[str, Any] | str | bytes) -> None:
        if self._ws is None:
            log.debug("source %r: send dropped (disconnected)", self.name)
            return
        if isinstance(payload, dict):
            payload = json.dumps(payload)
        await self._ws.send(payload)
