"""Binary sensor: is the bridge online."""

from __future__ import annotations

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .entity import RFBridgeConfigEntry, RFBridgeEntity


async def async_setup_entry(hass: HomeAssistant, entry: RFBridgeConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    async_add_entities([BridgeConnected(entry.runtime_data.bridge)])


class BridgeConnected(RFBridgeEntity, BinarySensorEntity):
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_name = "Connected"

    def __init__(self, bridge) -> None:
        super().__init__(bridge)
        self._attr_unique_id = f"{bridge.node}_connected"

    @property
    def is_on(self) -> bool:
        return self.bridge.available
