"""Client for one rf_bridge board over MQTT."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
import json
import logging
import time
from typing import Any
import uuid

from homeassistant.components.mqtt import ReceiveMessage, async_publish, async_subscribe
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError

from .const import TOPIC_PREFIX
from .protocol import PROTO_RTS, rts_request
from .storage import CounterStore

_LOGGER = logging.getLogger(__name__)

# The firmware ignores echoes of its own radio, but a fan that is told to toggle must not be
# toggled again by a frame we sent ourselves, so rx for a device is ignored briefly after tx.
RX_ECHO_GUARD_S = 3.0


class BridgeError(HomeAssistantError):
    """A transmit request failed."""


@dataclass
class TxResult:
    ok: bool
    id: str
    error: str | None = None
    frames: int | None = None
    ms: int | None = None


class RFBridge:
    """Availability, request/result correlation and rx fan-out for one board."""

    # Timing knobs are attributes so tests can shorten them.
    tx_timeout = 8.0
    max_attempts = 3
    busy_delay = 0.5

    def __init__(self, hass: HomeAssistant, node: str, counters: CounterStore) -> None:
        self.hass = hass
        self.node = node
        self.counters = counters
        self.base = f"{TOPIC_PREFIX}/{node}"
        self.status: str | None = None
        self.info: dict[str, Any] = {}
        self.last_result: TxResult | None = None
        self._lock = asyncio.Lock()  # one transmit request in flight per bridge
        self._waiters: dict[str, asyncio.Future[TxResult]] = {}
        self._listeners: list[CALLBACK_TYPE] = []
        self._rx_listeners: list[Callable[[dict[str, Any]], None]] = []
        self._unsubs: list[CALLBACK_TYPE] = []
        self._last_tx_at: dict[str, float] = {}

    # ------------------------------------------------------------------ lifecycle
    async def async_start(self) -> None:
        for suffix, handler in (
            ("status", self._on_status),
            ("info", self._on_info),
            ("tx/result", self._on_result),
            ("rx", self._on_rx),
        ):
            self._unsubs.append(await async_subscribe(self.hass, f"{self.base}/{suffix}", handler, qos=1))

    @callback
    def async_stop(self) -> None:
        for unsub in self._unsubs:
            unsub()
        self._unsubs.clear()
        self._fail_pending("integration unloaded")

    # ------------------------------------------------------------------ state
    @property
    def available(self) -> bool:
        return self.status == "online"

    @callback
    def async_add_listener(self, update: CALLBACK_TYPE) -> CALLBACK_TYPE:
        self._listeners.append(update)

        @callback
        def remove() -> None:
            if update in self._listeners:
                self._listeners.remove(update)

        return remove

    @callback
    def async_add_rx_listener(self, handler: Callable[[dict[str, Any]], None]) -> CALLBACK_TYPE:
        self._rx_listeners.append(handler)

        @callback
        def remove() -> None:
            if handler in self._rx_listeners:
                self._rx_listeners.remove(handler)

        return remove

    @callback
    def _notify(self) -> None:
        for update in list(self._listeners):
            update()

    @callback
    def _on_status(self, msg: ReceiveMessage) -> None:
        status = msg.payload if isinstance(msg.payload, str) else msg.payload.decode(errors="replace")
        self.status = status.strip()
        if not self.available:
            self._fail_pending("bridge went offline")
        self._notify()

    @callback
    def _on_info(self, msg: ReceiveMessage) -> None:
        try:
            info = json.loads(msg.payload)
        except (TypeError, ValueError):
            _LOGGER.debug("Ignoring malformed info from %s", self.node)
            return
        if isinstance(info, dict):
            self.info = info
            self._notify()

    @callback
    def _on_result(self, msg: ReceiveMessage) -> None:
        try:
            data = json.loads(msg.payload)
        except (TypeError, ValueError):
            return
        if not isinstance(data, dict) or not isinstance(data.get("id"), str):
            return
        result = TxResult(
            ok=data.get("ok") is True,
            id=data["id"],
            error=data.get("error") if isinstance(data.get("error"), str) else None,
            frames=data.get("frames") if type(data.get("frames")) is int else None,
            ms=data.get("ms") if type(data.get("ms")) is int else None,
        )
        waiter = self._waiters.get(result.id)
        if waiter is None:
            return  # someone else's request, or a result that arrived after we gave up
        self.last_result = result
        if not waiter.done():
            waiter.set_result(result)
        self._notify()

    @callback
    def _on_rx(self, msg: ReceiveMessage) -> None:
        try:
            data = json.loads(msg.payload)
        except (TypeError, ValueError):
            return
        if not isinstance(data, dict) or not isinstance(data.get("params"), dict):
            return
        for handler in list(self._rx_listeners):
            handler(data)

    def _fail_pending(self, reason: str) -> None:
        for waiter in list(self._waiters.values()):
            if not waiter.done():
                waiter.set_exception(BridgeError(reason))

    # ------------------------------------------------------------------ rx helpers
    def recently_transmitted(self, key: str) -> bool:
        last = self._last_tx_at.get(key)
        return last is not None and time.monotonic() - last < RX_ECHO_GUARD_S

    async def async_wait_rx(self, protocol: str, timeout: float) -> dict[str, Any]:
        """Wait for the next received frame of ``protocol`` (used by "learn")."""
        future: asyncio.Future[dict[str, Any]] = self.hass.loop.create_future()

        @callback
        def handler(data: dict[str, Any]) -> None:
            if data.get("proto") == protocol and not future.done():
                future.set_result(data)

        remove = self.async_add_rx_listener(handler)
        try:
            async with asyncio.timeout(timeout):
                return await future
        finally:
            remove()

    # ------------------------------------------------------------------ transmit
    async def async_transmit(self, request: dict[str, Any], *, echo_key: str | None = None) -> TxResult:
        """Send ``{"proto", "params"}``; correlate the result, retrying lost or busy requests."""
        async with self._lock:
            return await self._transmit_locked(request, echo_key)

    async def async_send_rts(self, address: int, command: str, repeats: int | None = None) -> TxResult:
        """Allocate and persist the next counter, then transmit (retries reuse that counter)."""
        async with self._lock:
            if not self.available:
                raise BridgeError(f"Bridge {self.node} is offline")
            counter = await self.counters.async_allocate(address)  # saved before anything is published
            request = rts_request(address, counter, command, repeats)
            assert request["proto"] == PROTO_RTS
            return await self._transmit_locked(request, None)

    async def _transmit_locked(self, request: dict[str, Any], echo_key: str | None) -> TxResult:
        attempt_ids: list[str] = []
        last_error = "no result"
        try:
            for attempt in range(self.max_attempts):
                if not self.available:
                    raise BridgeError(f"Bridge {self.node} is offline")
                rid = uuid.uuid4().hex[:16]
                attempt_ids.append(rid)
                waiter: asyncio.Future[TxResult] = self.hass.loop.create_future()
                self._waiters[rid] = waiter
                payload = json.dumps({"id": rid, **request}, separators=(",", ":"))
                await async_publish(self.hass, f"{self.base}/tx/set", payload, 1, False)
                try:
                    async with asyncio.timeout(self.tx_timeout):
                        result = await self._first_result(attempt_ids)
                except TimeoutError:
                    last_error = "timeout"
                    _LOGGER.debug("No tx result from %s for %s (attempt %d)", self.node, rid, attempt + 1)
                    continue
                if result.ok:
                    if echo_key:
                        self._last_tx_at[echo_key] = time.monotonic()
                    return result
                last_error = result.error or "failed"
                if result.error == "busy":
                    await asyncio.sleep(self.busy_delay)
                    continue
                break  # the firmware rejected the request; retrying cannot help
            raise BridgeError(f"Bridge {self.node} could not transmit: {last_error}")
        finally:
            for rid in attempt_ids:
                self._waiters.pop(rid, None)

    async def _first_result(self, ids: list[str]) -> TxResult:
        """Result for any attempt so far (a late answer to an earlier attempt still counts)."""
        done, _ = await asyncio.wait(
            [self._waiters[i] for i in ids if i in self._waiters], return_when=asyncio.FIRST_COMPLETED
        )
        result = next(iter(done)).result()
        self._waiters.pop(result.id, None)  # consumed: a later wait must not see it again
        return result
