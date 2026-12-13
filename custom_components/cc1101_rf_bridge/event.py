"""Event entity of an opening detector (gate sensor): fires "opened" when the gate opens."""

from __future__ import annotations

from typing import Any

from homeassistant.components.event import EventEntity
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import CONF_GATE_ID, SUBENTRY_GATE
from .entity import RFBridgeConfigEntry, RFDeviceEntity
from .protocol import GATE_DATA_OPENED, PROTO_GATE, format_gate_id, parse_hex

EVENT_OPENED = "opened"


async def async_setup_entry(hass: HomeAssistant, entry: RFBridgeConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    bridge = entry.runtime_data.bridge
    for subentry in entry.subentries.values():
        if subentry.subentry_type == SUBENTRY_GATE:
            async_add_entities([GateOpened(bridge, subentry)], config_subentry_id=subentry.subentry_id)


class GateOpened(RFDeviceEntity, EventEntity):
    """The sensor only transmits when the gate opens (closing sends nothing), so this is an event, not a state."""

    _attr_name = "Opening"
    _attr_event_types = [EVENT_OPENED]

    def __init__(self, bridge, subentry) -> None:
        super().__init__(bridge, subentry)
        self._attr_unique_id = f"{subentry.subentry_id}_opening"
        self._gate_id = parse_hex(subentry.data[CONF_GATE_ID], 0xFFFFF)

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(self.bridge.async_add_rx_listener(self._handle_rx))

    @callback
    def _handle_rx(self, data: dict[str, Any]) -> None:
        if data.get("proto") != PROTO_GATE:
            return
        params = data["params"]
        try:
            if parse_hex(str(params["id"]), 0xFFFFF) != self._gate_id:
                return
        except (KeyError, ValueError):
            return
        if params.get("data", GATE_DATA_OPENED) != GATE_DATA_OPENED:
            return
        self._trigger_event(EVENT_OPENED, {"id": format_gate_id(self._gate_id)})
        self.async_write_ha_state()
