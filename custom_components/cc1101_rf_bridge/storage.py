"""Persistent rolling-code counters.

Counters are keyed by blind address (not by device) so two entries, or a removed
and re-added blind, can never reuse a counter. The stored value is the *next*
counter to transmit. Every allocation is saved to disk before it is returned, so
a crash after publishing can waste a counter but never reuse one.
"""

from __future__ import annotations

import asyncio
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.storage import Store

from .const import DOMAIN, STORAGE_KEY, STORAGE_VERSION

COUNTER_MASK = 0xFFFF
_DATA_KEY = f"{DOMAIN}_counters"


class CounterUnknown(HomeAssistantError):
    """No counter is stored for an address (storage lost or never initialised)."""


class CounterStorageError(HomeAssistantError):
    """The stored counters cannot be used safely."""


class CounterStore:
    def __init__(self, hass: HomeAssistant) -> None:
        self._store: Store[dict[str, Any]] = Store(hass, STORAGE_VERSION, STORAGE_KEY, atomic_writes=True)
        self._counters: dict[int, int] = {}
        self._save_lock = asyncio.Lock()
        self._loaded = False

    async def async_load(self) -> None:
        try:
            data = await self._store.async_load()
        except NotImplementedError as err:  # written by a newer version: never guess
            raise CounterStorageError(
                "Counter storage was written by a newer version of this integration; "
                "refusing to load it so no counter is reused"
            ) from err
        counters: dict[int, int] = {}
        if data is not None:
            raw = data.get("counters") if isinstance(data, dict) else None
            if not isinstance(raw, dict):
                raise CounterStorageError("Counter storage is malformed")
            for key, value in raw.items():
                try:
                    address = int(key, 16)
                except (TypeError, ValueError) as err:
                    raise CounterStorageError(f"Bad address in counter storage: {key!r}") from err
                if type(value) is not int or not 0 <= value <= COUNTER_MASK:
                    raise CounterStorageError(f"Bad counter for address {key}")
                counters[address] = value
        self._counters = counters
        self._loaded = True

    def _snapshot(self) -> dict[str, Any]:
        return {"counters": {f"{a:06X}": c for a, c in sorted(self._counters.items())}}

    async def _async_save(self) -> None:
        async with self._save_lock:  # serialise; each save writes the latest state
            await self._store.async_save(self._snapshot())

    def get(self, address: int) -> int | None:
        """The next counter that would be used, or None if the address is unknown."""
        return self._counters.get(address)

    def __contains__(self, address: int) -> bool:
        return address in self._counters

    async def async_allocate(self, address: int) -> int:
        """Reserve the next counter, persist it, then return it."""
        counter = self._counters.get(address)
        if counter is None:
            raise CounterUnknown(
                f"No rolling-code counter is stored for address 0x{address:06X}. "
                "Set one with the cc1101_rf_bridge.set_counter action"
            )
        self._counters[address] = (counter + 1) & COUNTER_MASK
        await self._async_save()
        return counter

    async def async_set(self, address: int, next_counter: int) -> None:
        self._counters[address] = next_counter & COUNTER_MASK
        await self._async_save()

    async def async_skip(self, address: int, amount: int) -> int:
        """Advance a known counter (backup-restore recovery). Returns the new next counter."""
        current = self._counters.get(address)
        if current is None:
            raise CounterUnknown(f"No counter is stored for address 0x{address:06X}")
        new = (current + amount) & COUNTER_MASK
        await self.async_set(address, new)
        return new

    async def async_ensure(self, address: int, next_counter: int) -> None:
        """Create a counter, or raise it (never lower it) if one exists."""
        current = self._counters.get(address)
        if current is None or next_counter > current:
            await self.async_set(address, next_counter)


async def async_get_counters(hass: HomeAssistant) -> CounterStore:
    """Shared, lazily loaded counter store."""
    lock = hass.data.setdefault(f"{_DATA_KEY}_lock", asyncio.Lock())
    async with lock:
        store: CounterStore | None = hass.data.get(_DATA_KEY)
        if store is None:
            store = CounterStore(hass)
            await store.async_load()
            hass.data[_DATA_KEY] = store
        return store
