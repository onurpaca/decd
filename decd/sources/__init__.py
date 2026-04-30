"""External WebSocket source abstraction.

A `Source` is a config-declared, long-lived WebSocket connection that actions
can talk to. The base class owns the connect/reconnect supervisor: subclasses
implement `_open()` (open ws + handshake), `_run()` (message loop, returns
when the connection drops), and `_teardown()` (close ws). All three may
raise; the supervisor retries with exponential backoff (1s → 30s).

Home Assistant is one concrete implementation; a generic raw WebSocket
source is provided too. New backends register via `@register_source("name")`
and are instantiated by `make_source()` from a config spec.
"""

from __future__ import annotations

import asyncio
import logging
import os
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any, Callable

log = logging.getLogger("decd.sources")

_FIRST_CONNECT_TIMEOUT = 10.0
_BACKOFF_INITIAL = 1.0
_BACKOFF_MAX = 30.0


class Source(ABC):
    """Long-lived WebSocket connection with auto-reconnect."""

    name: str = ""

    def __init__(self) -> None:
        self._supervisor: asyncio.Task[None] | None = None
        self._closing = False
        self._connected = asyncio.Event()
        self._on_connected: list[Callable[[], Any]] = []

    # -- subclass API ------------------------------------------------------

    @abstractmethod
    async def _open(self) -> None:
        """Open the WS and perform any handshake. Raise on failure."""

    @abstractmethod
    async def _run(self) -> None:
        """Process incoming messages until the connection drops.

        Returns normally on graceful disconnect or raises on error;
        either way the supervisor will reconnect.
        """

    @abstractmethod
    async def _teardown(self) -> None:
        """Close the WS and clear per-connection state."""

    @property
    @abstractmethod
    def connected(self) -> bool: ...

    # -- public lifecycle --------------------------------------------------

    async def connect(self) -> None:
        """Start the supervisor task and wait briefly for first connect.

        Returns once the source is connected, or after a short timeout if
        the first attempt is still in flight (the supervisor keeps trying
        in the background).
        """
        if self._supervisor is not None:
            return
        self._closing = False
        self._supervisor = asyncio.create_task(self._supervise())
        try:
            await asyncio.wait_for(self._connected.wait(), timeout=_FIRST_CONNECT_TIMEOUT)
        except asyncio.TimeoutError:
            log.warning(
                "source %r: first connect still in flight — supervisor running in background",
                self.name,
            )

    async def close(self) -> None:
        self._closing = True
        if self._supervisor is not None:
            self._supervisor.cancel()
            try:
                await self._supervisor
            except (asyncio.CancelledError, Exception):
                pass
            self._supervisor = None
        try:
            await self._teardown()
        except Exception:
            log.exception("source %r: teardown error", self.name)

    async def send(self, payload: dict[str, Any] | str | bytes) -> None:
        """Send a message. Default: not supported. Override per backend."""
        raise NotImplementedError(f"{type(self).__name__} does not support send()")

    def on_connected(self, callback: Callable[[], Any]) -> None:
        """Register a callback fired after each successful (re)connect.

        The callback may be sync or async; async callbacks are scheduled as
        tasks. Fires *after* `_open()` returns, before message processing
        begins. Use this for initial-state fetches that must run on every
        reconnect (e.g. HA `get_states`).
        """
        self._on_connected.append(callback)

    def clear_listeners(self) -> None:
        """Drop all caller-registered subscribers. Subclasses extend this
        to clear their state/event subscriber maps as well; called by the
        daemon during config reload so the new BindManager + TriggerManager
        don't double-subscribe alongside the old ones."""
        self._on_connected.clear()

    # -- supervisor --------------------------------------------------------

    async def _supervise(self) -> None:
        backoff = _BACKOFF_INITIAL
        while not self._closing:
            try:
                await self._open()
                log.info("source %r: connected", self.name)
                self._connected.set()
                backoff = _BACKOFF_INITIAL
                for cb in self._on_connected:
                    try:
                        result = cb()
                        if asyncio.iscoroutine(result):
                            asyncio.create_task(result)
                    except Exception:
                        log.exception("source %r: on_connected callback failed", self.name)
                await self._run()
                log.info("source %r: connection closed", self.name)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.warning("source %r: %s", self.name, exc)
            finally:
                self._connected.clear()
                try:
                    await self._teardown()
                except Exception:
                    log.exception("source %r: teardown error during reconnect", self.name)
            if self._closing:
                break
            log.info("source %r: reconnecting in %.1fs", self.name, backoff)
            try:
                await asyncio.sleep(backoff)
            except asyncio.CancelledError:
                raise
            backoff = min(backoff * 2, _BACKOFF_MAX)


_SOURCE_REGISTRY: dict[str, type[Source]] = {}


def register_source(type_name: str) -> Callable[[type[Source]], type[Source]]:
    def deco(cls: type[Source]) -> type[Source]:
        _SOURCE_REGISTRY[type_name] = cls
        return cls
    return deco


def _resolve_token(spec: dict[str, Any]) -> str | None:
    """Resolve the token from `token_env` (env var name) or `token_file` (path)."""
    env_var = spec.get("token_env")
    if env_var:
        val = os.environ.get(env_var)
        if val:
            return val
    token_file = spec.get("token_file")
    if token_file:
        path = Path(str(token_file)).expanduser()
        if path.exists():
            return path.read_text().strip()
    return None


def make_source(spec: dict[str, Any]) -> Source:
    """Instantiate a source from its YAML spec dict."""
    type_name = spec.get("type")
    if not type_name:
        raise ValueError(f"source missing 'type': {spec}")
    cls = _SOURCE_REGISTRY.get(type_name)
    if cls is None:
        raise ValueError(f"unknown source type: {type_name!r}")
    name = spec.get("name") or type_name
    url = spec.get("url")
    if not url:
        raise ValueError(f"source {name!r} missing 'url'")
    token = _resolve_token(spec)
    src = cls.from_spec(name=name, url=url, token=token, spec=spec)
    src.name = name
    return src


# Import backends so their @register_source decorators run.
from decd.sources import home_assistant, http_poll, websocket  # noqa: E402,F401
