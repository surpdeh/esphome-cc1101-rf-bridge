"""Fan platform."""

from __future__ import annotations

from typing import Any

from homeassistant.components.fan import FanEntity, FanEntityFeature
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util.percentage import ordered_list_item_to_percentage, percentage_to_ordered_list_item

from .const import SUBENTRY_FAN
from .entity import RFBridgeConfigEntry, RFDeviceEntity
from .remote import LucciRemote


async def async_setup_entry(hass: HomeAssistant, entry: RFBridgeConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    for subentry in entry.subentries.values():
        if subentry.subentry_type == SUBENTRY_FAN:
            remote = entry.runtime_data.remotes[subentry.subentry_id]
            async_add_entities([LucciFan(entry.runtime_data.bridge, subentry, remote)], config_subentry_id=subentry.subentry_id)


class LucciFan(RFDeviceEntity, FanEntity):
    _attr_name = None
    _attr_assumed_state = True  # one-way remote: state is what we last sent or heard

    def __init__(self, bridge, subentry, remote: LucciRemote) -> None:
        super().__init__(bridge, subentry)
        self.remote = remote
        self._attr_unique_id = f"{subentry.subentry_id}_fan"
        self._attr_speed_count = len(remote.speeds)
        features = FanEntityFeature.SET_SPEED | FanEntityFeature.TURN_ON | FanEntityFeature.TURN_OFF
        if remote.supports_direction:
            features |= FanEntityFeature.DIRECTION
        self._attr_supported_features = features

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(self.remote.async_add_listener(self.async_write_ha_state))

    @property
    def is_on(self) -> bool:
        return self.remote.is_on

    @property
    def percentage(self) -> int | None:
        if not self.remote.is_on or self.remote.speed is None:
            return 0
        return ordered_list_item_to_percentage(self.remote.speeds, self.remote.speed)

    @property
    def current_direction(self) -> str | None:
        if not self.remote.supports_direction:
            return None
        return "reverse" if self.remote.reversed else "forward"

    async def async_set_percentage(self, percentage: int) -> None:
        if percentage == 0:
            await self.remote.async_turn_off()
        else:
            await self.remote.async_set_speed(percentage_to_ordered_list_item(self.remote.speeds, percentage))

    async def async_turn_on(self, percentage: int | None = None, preset_mode: str | None = None, **kwargs: Any) -> None:
        if percentage:
            await self.async_set_percentage(percentage)
        else:
            await self.remote.async_set_speed(self.remote.default_speed)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.remote.async_turn_off()

    async def async_set_direction(self, direction: str) -> None:
        await self.remote.async_set_reversed(direction == "reverse")
