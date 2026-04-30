"""Home Assistant WebSocket source."""

from __future__ import annotations

import asyncio
import itertools
import json
import logging
from typing import Any, Callable

import websockets

from decd.sources import Source, register_source

log = logging.getLogger("decd.sources.ha")

_RESULT_TIMEOUT = 10.0


@register_source("home_assistant")
class HomeAssistantSource(Source):
    """HA WebSocket client with entity state cache."""

    def __init__(self, url: str, token: str) -> None:
        super().__init__()
        self.url = url
        self.token = token
        self._ws: Any = None
        self._states: dict[str, dict[str, Any]] = {}
        self._subscribers: list[Callable[[str, Any], None]] = []
        # Per-event-type subscribers, populated by on_event(); the source
        # auto-(re)subscribes to each registered type after every connect.
        self._event_subs: dict[str, list[Callable[[dict[str, Any]], None]]] = {}
        self._ids = itertools.count(1)
        self._pending: dict[int, asyncio.Future[dict[str, Any]]] = {}

    @classmethod
    def from_spec(cls, name: str, url: str, token: str | None,
                  spec: dict[str, Any]) -> "HomeAssistantSource":
        if not token:
            raise ValueError(f"source {name!r}: HA requires a token")
        return cls(url=url, token=token)

    @property
    def connected(self) -> bool:
        return self._connected.is_set() and self._ws is not None

    async def _open(self) -> None:
        self._ws = await websockets.connect(self.url)
        # HA sends {"type": "auth_required"} first.
        hello = json.loads(await self._ws.recv())
        if hello.get("type") != "auth_required":
            raise RuntimeError(f"unexpected HA hello: {hello}")
        await self._ws.send(json.dumps({"type": "auth", "access_token": self.token}))
        resp = json.loads(await self._ws.recv())
        if resp.get("type") != "auth_ok":
            raise RuntimeError(f"HA auth failed: {resp}")
        # Always subscribe to state_changed (drives the bind manager).
        await self._ws.send(json.dumps({
            "id": next(self._ids),
            "type": "subscribe_events",
            "event_type": "state_changed",
        }))
        # Re-subscribe to any caller-registered event types, since HA
        # subscriptions don't survive a reconnect.
        for event_type in self._event_subs:
            await self._ws.send(json.dumps({
                "id": next(self._ids),
                "type": "subscribe_events",
                "event_type": event_type,
            }))

    async def _run(self) -> None:
        if self._ws is None:
            return
        async for msg in self._ws:
            data = json.loads(msg)
            mtype = data.get("type")
            if mtype == "result":
                fut = self._pending.pop(data.get("id", -1), None)
                if fut and not fut.done():
                    fut.set_result(data)
                continue
            if mtype != "event":
                continue
            event = data.get("event", {})
            etype = event.get("event_type")
            if etype == "state_changed":
                entity_id = event["data"]["entity_id"]
                new_state = event["data"].get("new_state")
                if new_state is not None:
                    self._states[entity_id] = new_state
                for cb in self._subscribers:
                    try:
                        cb(entity_id, new_state)
                    except Exception:
                        log.exception("subscriber failed")
            # Fan out to per-event-type listeners regardless of name; this
            # handles caller-registered events (`automation_triggered`,
            # custom user events, etc.) without special-casing them.
            for cb in self._event_subs.get(etype or "", ()):
                try:
                    cb(event)
                except Exception:
                    log.exception("event subscriber for %r failed", etype)

    async def _teardown(self) -> None:
        for fut in self._pending.values():
            if not fut.done():
                fut.set_exception(ConnectionError("source disconnected"))
        self._pending.clear()
        if self._ws:
            try:
                await self._ws.close()
            except Exception:
                pass
            self._ws = None

    # -- public API --------------------------------------------------------

    def on_state_change(self, callback: Callable[[str, Any], None]) -> None:
        self._subscribers.append(callback)

    def clear_listeners(self) -> None:
        super().clear_listeners()
        self._subscribers.clear()
        self._event_subs.clear()

    def on_event(self, event_type: str,
                 callback: Callable[[dict[str, Any]], None]) -> None:
        """Subscribe to a HA event type beyond `state_changed`.

        The callback receives the full event dict (`event_type`, `data`,
        `origin`, `time_fired`, `context`). The source re-subscribes on
        every reconnect so callers don't need to re-register.
        """
        new_type = event_type not in self._event_subs
        self._event_subs.setdefault(event_type, []).append(callback)
        if new_type and self._ws is not None:
            asyncio.create_task(self._ws.send(json.dumps({
                "id": next(self._ids),
                "type": "subscribe_events",
                "event_type": event_type,
            })))

    def get_state(self, entity_id: str) -> dict[str, Any] | None:
        return self._states.get(entity_id)

    def all_states(self) -> dict[str, dict[str, Any]]:
        """Return the current state cache (entity_id → state dict)."""
        return dict(self._states)

    async def _request(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Send a request and await the matching `result` reply."""
        if self._ws is None:
            raise ConnectionError("source disconnected")
        msg_id = next(self._ids)
        payload = {"id": msg_id, **payload}
        loop = asyncio.get_running_loop()
        fut: asyncio.Future[dict[str, Any]] = loop.create_future()
        self._pending[msg_id] = fut
        try:
            await self._ws.send(json.dumps(payload))
            return await asyncio.wait_for(fut, timeout=_RESULT_TIMEOUT)
        finally:
            self._pending.pop(msg_id, None)

    async def fetch_states(self) -> None:
        """Refresh the local state cache from HA via `get_states`.

        Notifies subscribers for every entity so bound keys re-render with
        the authoritative current state. Call this after each connect to
        avoid showing stale info when the daemon (or HA) was restarted.
        """
        try:
            result = await self._request({"type": "get_states"})
        except (asyncio.TimeoutError, ConnectionError) as exc:
            log.warning("source %r: get_states failed: %s", self.name, exc)
            return
        if not result.get("success"):
            log.warning("source %r: get_states unsuccessful: %s", self.name, result)
            return
        for state in result.get("result") or []:
            entity_id = state.get("entity_id")
            if not entity_id:
                continue
            self._states[entity_id] = state
            for cb in self._subscribers:
                try:
                    cb(entity_id, state)
                except Exception:
                    log.exception("subscriber failed")

    async def call_service(
        self, domain: str, service: str, data: dict[str, Any] | None = None
    ) -> None:
        if self._ws is None:
            log.debug("source %r: call_service dropped (disconnected)", self.name)
            return
        payload: dict[str, Any] = {
            "id": next(self._ids),
            "type": "call_service",
            "domain": domain,
            "service": service,
        }
        if data:
            entity_id = data.pop("entity_id", None)
            if entity_id is not None:
                payload["target"] = {"entity_id": entity_id}
            if data:
                payload["service_data"] = data
        await self._ws.send(json.dumps(payload))

    async def send(self, payload: dict[str, Any] | str | bytes) -> None:
        if self._ws is None:
            log.debug("source %r: send dropped (disconnected)", self.name)
            return
        if isinstance(payload, dict):
            payload = json.dumps({"id": next(self._ids), **payload})
        await self._ws.send(payload)
