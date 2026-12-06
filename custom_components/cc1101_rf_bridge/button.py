"""Button platform: PROG, to pair a virtual remote with a blind."""

from __future__ import annotations

from homeassistant.components.button import ButtonEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import CONF_ADDRESS, SUBENTRY_BLIND
from .entity import RFBridgeConfigEntry, RFDeviceEntity
from .protocol import parse_hex


async def async_setup_entry(hass: HomeAssistant, entry: RFBridgeConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    for subentry in entry.subentries.values():
        if subentry.subentry_type == SUBENTRY_BLIND:
            async_add_entities([ProgButton(entry.runtime_data.bridge, subentry)], config_subentry_id=subentry.subentry_id)


class ProgButton(RFDeviceEntity, ButtonEntity):
    """Sends PROG (the blind must be in programming mode, see the pairing guide)."""

    _attr_name = "Pair (PROG)"
    _attr_entity_category = EntityCategory.CONFIG

    def __init__(self, bridge, subentry) -> None:
        super().__init__(bridge, subentry)
        self._attr_unique_id = f"{subentry.subentry_id}_prog"
        self._address = parse_hex(subentry.data[CONF_ADDRESS], 0xFFFFFF)

    async def async_press(self) -> None:
        await self.bridge.async_send_rts(self._address, "prog")
