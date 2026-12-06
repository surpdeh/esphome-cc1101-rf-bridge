"""Light platform: the light on a Lucci fan (a toggle button on the remote)."""

from __future__ import annotations

from typing import Any

from homeassistant.components.light import ColorMode, LightEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import SUBENTRY_FAN
from .entity import RFBridgeConfigEntry, RFDeviceEntity
from .remote import LucciRemote


async def async_setup_entry(hass: HomeAssistant, entry: RFBridgeConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    for subentry in entry.subentries.values():
        if subentry.subentry_type == SUBENTRY_FAN:
            remote = entry.runtime_data.remotes[subentry.subentry_id]
            if remote.has_light:
                async_add_entities([LucciLight(entry.runtime_data.bridge, subentry, remote)], config_subentry_id=subentry.subentry_id)


class LucciLight(RFDeviceEntity, LightEntity):
    _attr_name = "Light"
    _attr_assumed_state = True
    _attr_color_mode = ColorMode.ONOFF
    _attr_supported_color_modes = {ColorMode.ONOFF}

    def __init__(self, bridge, subentry, remote: LucciRemote) -> None:
        super().__init__(bridge, subentry)
        self.remote = remote
        self._attr_unique_id = f"{subentry.subentry_id}_light"

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(self.remote.async_add_listener(self.async_write_ha_state))

    @property
    def is_on(self) -> bool:
        return self.remote.light_on

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self.remote.async_set_light(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self.remote.async_set_light(False)
