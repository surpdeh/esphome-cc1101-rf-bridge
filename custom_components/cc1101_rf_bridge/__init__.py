"""CC1101 RF bridge: Home Assistant side of the rf_bridge ESPHome firmware."""

from __future__ import annotations

import logging

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.exceptions import ConfigEntryError, ServiceValidationError
from homeassistant.helpers import config_validation as cv, device_registry as dr

from .bridge import RFBridge
from .const import (
    CONF_DIP,
    CONF_LIGHT,
    CONF_NODE,
    CONF_PROTOCOL,
    CONF_REMOTE_ID,
    DEFAULT_SKIP_AHEAD,
    DOMAIN,
    SERVICE_SET_COUNTER,
    SERVICE_SKIP_COUNTER,
    SUBENTRY_FAN,
)
from .entity import RFBridgeConfigEntry, RuntimeData, bridge_device
from .protocol import PROTO_UC7216T, parse_hex
from .remote import LucciRemote
from .storage import CounterStorageError, CounterUnknown, async_get_counters

_LOGGER = logging.getLogger(__name__)

PLATFORMS = [
    Platform.BINARY_SENSOR,
    Platform.BUTTON,
    Platform.COVER,
    Platform.EVENT,
    Platform.FAN,
    Platform.LIGHT,
    Platform.SENSOR,
]

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

_ADDRESS = vol.All(cv.string, lambda v: _hex_address(v))


def _hex_address(value: str) -> int:
    try:
        return parse_hex(value, 0xFFFFFF)
    except ValueError as err:
        raise vol.Invalid("address must be a 24-bit hex number such as 0xABCDEF") from err


SET_COUNTER_SCHEMA = vol.Schema(
    {vol.Required("address"): _ADDRESS, vol.Required("counter"): vol.All(vol.Coerce(int), vol.Range(min=0, max=0xFFFF))}
)
SKIP_COUNTER_SCHEMA = vol.Schema(
    {
        vol.Required("address"): _ADDRESS,
        vol.Optional("amount", default=DEFAULT_SKIP_AHEAD): vol.All(vol.Coerce(int), vol.Range(min=1, max=0xFFFF)),
    }
)


async def async_setup(hass: HomeAssistant, config: dict) -> bool:
    async def set_counter(call: ServiceCall) -> None:
        counters = await async_get_counters(hass)
        await counters.async_set(call.data["address"], call.data["counter"])

    async def skip_counter(call: ServiceCall) -> None:
        counters = await async_get_counters(hass)
        try:
            await counters.async_skip(call.data["address"], call.data["amount"])
        except CounterUnknown as err:
            raise ServiceValidationError(str(err)) from err

    hass.services.async_register(DOMAIN, SERVICE_SET_COUNTER, set_counter, SET_COUNTER_SCHEMA)
    hass.services.async_register(DOMAIN, SERVICE_SKIP_COUNTER, skip_counter, SKIP_COUNTER_SCHEMA)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: RFBridgeConfigEntry) -> bool:
    try:
        counters = await async_get_counters(hass)
    except CounterStorageError as err:
        raise ConfigEntryError(str(err)) from err

    node = entry.data[CONF_NODE]
    bridge = RFBridge(hass, node, counters)
    await bridge.async_start()
    entry.async_on_unload(bridge.async_stop)

    dr.async_get(hass).async_get_or_create(config_entry_id=entry.entry_id, **bridge_device(node))

    runtime = RuntimeData(bridge=bridge)
    for subentry in entry.subentries.values():
        if subentry.subentry_type != SUBENTRY_FAN:
            continue
        remote = LucciRemote(
            bridge,
            subentry.data[CONF_PROTOCOL],
            subentry.data[CONF_DIP] if subentry.data[CONF_PROTOCOL] == PROTO_UC7216T else subentry.data[CONF_REMOTE_ID],
            subentry.data.get(CONF_LIGHT, True),
        )
        runtime.remotes[subentry.subentry_id] = remote
        entry.async_on_unload(bridge.async_add_rx_listener(remote.async_handle_rx))
    entry.runtime_data = runtime

    entry.async_on_unload(entry.add_update_listener(_async_reload))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def _async_reload(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: RFBridgeConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
