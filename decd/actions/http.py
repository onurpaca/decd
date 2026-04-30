"""HTTP action — fire a request to a webhook / REST endpoint.

Stdlib `urllib.request` only — no extra deps. The request runs in a
worker thread (`run_in_executor`) so a slow endpoint doesn't block the
event loop. Response is read just enough to mark the connection clean
and then dropped; we don't expose response bodies as action outputs (no
action-output-pipeline yet).
"""

from __future__ import annotations

import asyncio
import json as _json
import logging
from typing import Any
from urllib.error import URLError
from urllib.request import Request, urlopen

from decd.actions import Action, register_action

log = logging.getLogger("decd.actions.http")


@register_action("http")
class HTTPAction(Action):
    def __init__(
        self,
        url: str,
        method: str = "GET",
        headers: dict[str, Any] | None = None,
        body: Any = None,
        json: Any = None,
        timeout: float = 5.0,
        **kwargs: object,
    ) -> None:
        self.url = url
        self.method = method.upper()
        self.headers = {str(k): str(v) for k, v in (headers or {}).items()}
        self.body = body
        self.json = json
        self.timeout = float(timeout)

    def _build_payload(self) -> bytes | None:
        if self.json is not None:
            self.headers.setdefault("Content-Type", "application/json")
            return _json.dumps(self.json).encode("utf-8")
        if self.body is None:
            return None
        if isinstance(self.body, (bytes, bytearray)):
            return bytes(self.body)
        if isinstance(self.body, str):
            return self.body.encode("utf-8")
        # mappings/lists become JSON for ergonomics
        self.headers.setdefault("Content-Type", "application/json")
        return _json.dumps(self.body).encode("utf-8")

    def _do_request(self) -> int:
        req = Request(self.url, method=self.method, headers=self.headers,
                      data=self._build_payload())
        try:
            with urlopen(req, timeout=self.timeout) as resp:
                resp.read(0)  # ensure handshake completed
                return resp.status
        except URLError as exc:
            log.warning("http %s %s failed: %s", self.method, self.url, exc)
            return 0

    async def execute(self, ctx: dict[str, object]) -> None:
        if not self.url:
            return
        loop = asyncio.get_running_loop()
        await loop.run_in_executor(None, self._do_request)
