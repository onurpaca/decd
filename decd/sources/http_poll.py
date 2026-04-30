"""HTTP polling source.

Periodically GETs a URL and delivers the response body to subscribers as
if it were an inbound WebSocket message — `on_message(text)` callbacks
fire on every fetch, regardless of whether the body actually changed.
This makes `bind: path: "$.foo"` and `triggers: match:` work uniformly
against polled REST APIs (weather, smart-home gateways without WS,
internal status endpoints, etc.).

Auth modes mirror `WebSocketSource`:
    bearer | header:<Name> | query:<param> | none

Config:
    sources:
      - name: weather
        type: http_poll
        url: "https://api.example.com/v1/weather?city=istanbul"
        interval: 5m
        token_env: WEATHER_TOKEN
        auth: bearer
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from typing import Any, Callable
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from decd.sources import Source, register_source

log = logging.getLogger("decd.sources.http")

_DURATION_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*(s|sec|m|min|h|hr)?\s*$", re.IGNORECASE)
_DURATION_MULT = {"s": 1, "sec": 1, "m": 60, "min": 60, "h": 3600, "hr": 3600, "": 1}


def _parse_interval(value: Any, default: float = 60.0) -> float:
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        m = _DURATION_RE.match(value)
        if m:
            n = float(m.group(1))
            unit = (m.group(2) or "").lower()
            return n * _DURATION_MULT[unit]
    return default


@register_source("http_poll")
class HTTPPollSource(Source):
    """Polls an HTTP endpoint on an interval; delivers response bodies."""

    def __init__(
        self,
        url: str,
        interval: float = 60.0,
        token: str | None = None,
        auth: str = "bearer",
        headers: dict[str, str] | None = None,
        timeout: float = 10.0,
    ) -> None:
        super().__init__()
        self.url = url
        self.interval = interval
        self.token = token
        self.auth = auth
        self.headers = dict(headers or {})
        self.timeout = timeout
        self._subscribers: list[Callable[[str], None]] = []
        # The "connection" is the polling loop itself; we just use this
        # to signal the loop should stop on close().
        self._stopping = False

    @classmethod
    def from_spec(cls, name: str, url: str, token: str | None,
                  spec: dict[str, Any]) -> "HTTPPollSource":
        return cls(
            url=url,
            interval=_parse_interval(spec.get("interval"), default=60.0),
            token=token,
            auth=str(spec.get("auth", "bearer")),
            headers={str(k): str(v) for k, v in (spec.get("headers") or {}).items()},
            timeout=float(spec.get("timeout", 10.0)),
        )

    @property
    def connected(self) -> bool:
        return self._connected.is_set()

    def _build_request(self) -> Request:
        url = self.url
        headers = dict(self.headers)
        if self.token and self.auth != "none":
            if self.auth == "bearer":
                headers.setdefault("Authorization", f"Bearer {self.token}")
            elif self.auth.startswith("header:"):
                headers.setdefault(self.auth.split(":", 1)[1], self.token)
            elif self.auth.startswith("query:"):
                param = self.auth.split(":", 1)[1]
                sep = "&" if "?" in url else "?"
                url = f"{url}{sep}{urlencode({param: self.token})}"
            else:
                raise ValueError(f"unknown auth mode: {self.auth!r}")
        return Request(url, headers=headers, method="GET")

    def _fetch_sync(self) -> str | None:
        req = self._build_request()
        try:
            with urlopen(req, timeout=self.timeout) as resp:
                body = resp.read()
                return body.decode("utf-8", errors="replace") if body else ""
        except URLError as exc:
            log.warning("source %r: fetch failed: %s", self.name, exc)
            return None

    async def _open(self) -> None:
        # No persistent connection — verify reachability with one request
        # so the supervisor's first-connect signal is meaningful (and so a
        # wrong URL fails fast at startup instead of silently looping).
        loop = asyncio.get_running_loop()
        body = await loop.run_in_executor(None, self._fetch_sync)
        if body is None:
            raise ConnectionError(f"first fetch from {self.url!r} failed")
        # Deliver the first body too, so subscribers warm up immediately.
        self._dispatch(body)

    async def _run(self) -> None:
        loop = asyncio.get_running_loop()
        while not self._stopping:
            try:
                await asyncio.sleep(self.interval)
            except asyncio.CancelledError:
                raise
            if self._stopping:
                return
            body = await loop.run_in_executor(None, self._fetch_sync)
            if body is None:
                # Treat fetch failure as "connection drop" so the supervisor
                # backs off and retries with the configured policy.
                return
            self._dispatch(body)

    async def _teardown(self) -> None:
        self._stopping = False  # reset for next supervisor cycle

    def _dispatch(self, body: str) -> None:
        for cb in self._subscribers:
            try:
                cb(body)
            except Exception:
                log.exception("http_poll subscriber failed")

    # -- public API --------------------------------------------------------

    def on_message(self, callback: Callable[[str], None]) -> None:
        self._subscribers.append(callback)

    def clear_listeners(self) -> None:
        super().clear_listeners()
        self._subscribers.clear()

    async def send(self, payload: dict[str, Any] | str | bytes) -> None:
        # HTTP polling is read-only.
        log.debug("source %r: send() ignored (http_poll is read-only)", self.name)
