"""Cover platform: an RTS blind with a time-based position estimate."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from homeassistant.components.cover import ATTR_POSITION, CoverEntity, CoverEntityFeature
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.event import async_call_later, async_track_time_interval
from homeassistant.helpers.restore_state import RestoreEntity

from .const import CONF_ADDRESS, CONF_TRAVEL_DOWN, CONF_TRAVEL_UP, SUBENTRY_BLIND
from .entity import RFBridgeConfigEntry, RFDeviceEntity
from .protocol import parse_hex
from .tracker import PositionTracker

UPDATE_INTERVAL = timedelta(seconds=1)


async def async_setup_entry(hass: HomeAssistant, entry: RFBridgeConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    for subentry in entry.subentries.values():
        if subentry.subentry_type == SUBENTRY_BLIND:
            async_add_entities([RTSCover(entry.runtime_data.bridge, subentry)], config_subentry_id=subentry.subentry_id)


class RTSCover(RFDeviceEntity, CoverEntity, RestoreEntity):
    _attr_name = None
    _attr_assumed_state = True
    _attr_supported_features = (
        CoverEntityFeature.OPEN | CoverEntityFeature.CLOSE | CoverEntityFeature.STOP | CoverEntityFeature.SET_POSITION
    )

    def __init__(self, bridge, subentry) -> None:
        super().__init__(bridge, subentry)
        self._attr_unique_id = f"{subentry.subentry_id}_cover"
        self._address = parse_hex(subentry.data[CONF_ADDRESS], 0xFFFFFF)
        self._tracker = PositionTracker(subentry.data[CONF_TRAVEL_UP], subentry.data[CONF_TRAVEL_DOWN])
        self._stop_timer: CALLBACK_TYPE | None = None
        self._tick: CALLBACK_TYPE | None = None

    def _now(self) -> float:
        return self.hass.loop.time()

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        if (last := await self.async_get_last_state()) is not None:
            position = last.attributes.get("current_position")
            if isinstance(position, int | float):
                self._tracker = PositionTracker(self._tracker.travel_up, self._tracker.travel_down, float(position))
        self.async_on_remove(self._cancel_timers)

    @callback
    def _cancel_timers(self) -> None:
        if self._stop_timer:
            self._stop_timer()
            self._stop_timer = None
        if self._tick:
            self._tick()
            self._tick = None

    # ------------------------------------------------------------------ state
    @property
    def current_cover_position(self) -> int | None:
        position = self._tracker.position_at(self._now())
        return None if position is None else round(position)

    @property
    def is_opening(self) -> bool:
        return self._tracker.direction > 0

    @property
    def is_closing(self) -> bool:
        return self._tracker.direction < 0

    @property
    def is_closed(self) -> bool | None:
        position = self.current_cover_position
        return None if position is None else position == 0

    # ------------------------------------------------------------------ motion
    async def _move(self, command: str, direction: int, stop_after: float | None) -> None:
        await self.bridge.async_send_rts(self._address, command)
        now = self._now()
        self._cancel_timers()
        self._tracker.start(direction, now)
        travel = self._tracker.travel_up if direction > 0 else self._tracker.travel_down
        self._tick = async_track_time_interval(self.hass, self._on_tick, UPDATE_INTERVAL)
        if stop_after is None:  # run to the end stop, which the blind stops by itself
            self._stop_timer = async_call_later(self.hass, travel + 1, self._on_end)
        else:
            self._stop_timer = async_call_later(self.hass, stop_after, self._on_target)
        self.async_write_ha_state()

    @callback
    def _on_tick(self, _now: Any) -> None:
        if self._tracker.reached_end(self._now()):
            self._finish()
        self.async_write_ha_state()

    @callback
    def _on_end(self, _now: Any) -> None:
        self._finish()

    @callback
    def _finish(self) -> None:
        self._tracker.stop(self._now())
        self._cancel_timers()
        self.async_write_ha_state()

    async def _on_target(self, _now: Any) -> None:
        self._stop_timer = None
        try:
            await self.bridge.async_send_rts(self._address, "stop")
        except HomeAssistantError:
            self.async_write_ha_state()
            raise
        self._finish()

    async def async_open_cover(self, **kwargs: Any) -> None:
        await self._move("up", 1, None)

    async def async_close_cover(self, **kwargs: Any) -> None:
        await self._move("down", -1, None)

    async def async_stop_cover(self, **kwargs: Any) -> None:
        await self.bridge.async_send_rts(self._address, "stop")
        self._finish()

    async def async_set_cover_position(self, **kwargs: Any) -> None:
        target = kwargs[ATTR_POSITION]
        if target >= 100:
            await self.async_open_cover()
        elif target <= 0:
            await self.async_close_cover()
        else:
            now = self._now()
            seconds = self._tracker.seconds_to(target, now)
            if seconds is None:
                raise HomeAssistantError("The position is unknown: open or close the blind fully once first")
            current = self._tracker.position_at(now)
            if seconds <= 0 or current is None or round(current) == target:
                return
            if target > current:
                await self._move("up", 1, seconds)
            else:
                await self._move("down", -1, seconds)
