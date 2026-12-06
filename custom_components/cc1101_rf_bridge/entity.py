"""Shared entity base classes and runtime data."""

from __future__ import annotations

from dataclasses import dataclass, field

from homeassistant.config_entries import ConfigEntry, ConfigSubentry
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import Entity

from .bridge import RFBridge
from .const import DOMAIN
from .remote import LucciRemote


@dataclass
class RuntimeData:
    bridge: RFBridge
    remotes: dict[str, LucciRemote] = field(default_factory=dict)  # by subentry id


type RFBridgeConfigEntry = ConfigEntry[RuntimeData]


def bridge_device(node: str) -> DeviceInfo:
    return DeviceInfo(identifiers={(DOMAIN, node)}, name=node, manufacturer="CC1101 RF bridge", model="ESPHome rf_bridge")


class RFBridgeEntity(Entity):
    """Entity of the bridge board itself (diagnostics)."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, bridge: RFBridge) -> None:
        self.bridge = bridge
        self._attr_device_info = bridge_device(bridge.node)

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(self.bridge.async_add_listener(self.async_write_ha_state))


class RFDeviceEntity(RFBridgeEntity):
    """Entity of a fan or blind; unavailable while the bridge is offline."""

    def __init__(self, bridge: RFBridge, subentry: ConfigSubentry) -> None:
        super().__init__(bridge)
        self.subentry = subentry
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, subentry.subentry_id)},
            name=subentry.title,
            via_device=(DOMAIN, bridge.node),
            manufacturer="CC1101 RF bridge",
        )

    @property
    def available(self) -> bool:
        return self.bridge.available
