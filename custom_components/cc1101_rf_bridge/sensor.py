"""Diagnostic sensors of the bridge: firmware version and the last transmit result."""

from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import SensorEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .entity import RFBridgeConfigEntry, RFBridgeEntity


async def async_setup_entry(hass: HomeAssistant, entry: RFBridgeConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    bridge = entry.runtime_data.bridge
    async_add_entities([FirmwareVersion(bridge), LastTransmit(bridge)])


class FirmwareVersion(RFBridgeEntity, SensorEntity):
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_name = "Firmware version"

    def __init__(self, bridge) -> None:
        super().__init__(bridge)
        self._attr_unique_id = f"{bridge.node}_version"

    @property
    def native_value(self) -> str | None:
        version = self.bridge.info.get("version")
        return version if isinstance(version, str) else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        keys = ("protocols", "freq_mhz", "rx_freq_mhz", "power_dbm", "rx")
        return {k: self.bridge.info[k] for k in keys if k in self.bridge.info}


class LastTransmit(RFBridgeEntity, SensorEntity):
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_name = "Last transmit"

    def __init__(self, bridge) -> None:
        super().__init__(bridge)
        self._attr_unique_id = f"{bridge.node}_last_tx"

    @property
    def native_value(self) -> str | None:
        result = self.bridge.last_result
        if result is None:
            return None
        return "ok" if result.ok else (result.error or "failed")

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        result = self.bridge.last_result
        if result is None:
            return {}
        return {"id": result.id, "frames": result.frames, "duration_ms": result.ms}
