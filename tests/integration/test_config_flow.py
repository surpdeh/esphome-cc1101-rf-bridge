"""Config flow and subentry flows."""

from __future__ import annotations

import asyncio
from unittest.mock import patch

import pytest
from homeassistant import config_entries
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import async_fire_mqtt_message

from custom_components.cc1101_rf_bridge import config_flow
from custom_components.cc1101_rf_bridge.const import DOMAIN, STORAGE_KEY
from custom_components.cc1101_rf_bridge.protocol import parse_hex

from .conftest import BASE, NODE, add_entry

pytestmark = pytest.mark.usefixtures("mqtt_mock")


async def _start_bridge_flow(hass, node=NODE):
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    assert result["type"] is FlowResultType.FORM
    return await hass.config_entries.flow.async_configure(result["flow_id"], {"node": node})


async def test_add_bridge_when_online(hass):
    async def announce_soon():
        await asyncio.sleep(0.05)
        async_fire_mqtt_message(hass, f"{BASE}/status", "online", 1, False)

    task = hass.async_create_task(announce_soon())
    result = await _start_bridge_flow(hass)
    await task
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == {"node": NODE} and result["title"] == NODE


async def test_add_bridge_no_response_and_offline(hass):
    with patch.object(config_flow, "PROBE_TIMEOUT", 0.1):
        result = await _start_bridge_flow(hass)
        assert result["type"] is FlowResultType.FORM and result["errors"] == {"base": "no_response"}

        async def offline_soon():
            await asyncio.sleep(0.02)
            async_fire_mqtt_message(hass, f"{BASE}/status", "offline", 1, False)

        task = hass.async_create_task(offline_soon())
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"node": NODE})
        await task
        assert result["errors"] == {"base": "bridge_offline"}


async def test_node_name_is_validated_and_unique(hass, board):
    result = await _start_bridge_flow(hass, "bad/topic")
    assert result["errors"] == {"node": "invalid_node"}
    await add_entry(hass, board)
    result = await _start_bridge_flow(hass)
    assert result["type"] is FlowResultType.ABORT and result["reason"] == "already_configured"


async def _subentry(hass, entry, kind):
    return await hass.config_entries.subentries.async_init((entry.entry_id, kind), context={"source": "user"})


async def _next(hass, result, data=None):
    return await hass.config_entries.subentries.async_configure(result["flow_id"], data)


async def _fan_to_code_menu(hass, entry, protocol, name="Lounge", light=True):
    result = await _subentry(hass, entry, "fan")
    assert result["type"] is FlowResultType.FORM
    result = await _next(hass, result, {"name": name, "protocol": protocol, "light": light})
    assert result["type"] is FlowResultType.MENU
    return result


async def test_add_fan_by_dip(hass, board):
    entry = await add_entry(hass, board)
    result = await _fan_to_code_menu(hass, entry, "lucci_uc7216t")
    result = await _next(hass, result, {"next_step_id": "manual"})
    result = await _next(hass, result, {"dip": "1-2-0-0"})
    assert result["errors"] == {"dip": "invalid_dip"}
    result = await _next(hass, result, {"dip": "1-0-0-1"})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert hass.states.get("fan.lounge") is not None and hass.states.get("light.lounge_light") is not None
    # the same code cannot be added twice
    result = await _fan_to_code_menu(hass, entry, "lucci_uc7216t", name="Again")
    result = await _next(hass, result, {"next_step_id": "manual"})
    result = await _next(hass, result, {"dip": "1-0-0-1"})
    assert result["type"] is FlowResultType.ABORT and result["reason"] == "already_configured"


async def test_add_fan_by_remote_id_without_light(hass, board):
    entry = await add_entry(hass, board)
    result = await _fan_to_code_menu(hass, entry, "lucci_213280", light=False)
    result = await _next(hass, result, {"next_step_id": "manual"})
    assert (await _next(hass, result, {"remote_id": "0x1FFFF"}))["errors"] == {"remote_id": "invalid_remote_id"}
    result = await _next(hass, result, {"remote_id": "f00d"})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    sub = next(iter(entry.subentries.values()))
    assert sub.data == {"protocol": "lucci_213280", "remote_id": "0xF00D", "light": False}
    assert hass.states.get("fan.lounge") is not None and hass.states.get("light.lounge_light") is None


async def test_learn_fan_from_remote(hass, board):
    entry = await add_entry(hass, board)
    result = await _fan_to_code_menu(hass, entry, "lucci_213280")
    result = await _next(hass, result, {"next_step_id": "learn"})
    assert result["type"] is FlowResultType.SHOW_PROGRESS
    board.rx("lucci_uc7216t", {"dip": "0-0-0-1", "button": "HI"})  # a different model is ignored
    board.rx("lucci_213280", {"remote_id": "0x46f3", "button": "SPEED3"})
    await hass.async_block_till_done()
    result = await _next(hass, result)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert next(iter(entry.subentries.values())).data["remote_id"] == "0x46F3"


async def test_learn_timeout_offers_retry_or_manual(hass, board):
    entry = await add_entry(hass, board)
    with patch.object(config_flow, "LEARN_TIMEOUT", 0.05):
        result = await _fan_to_code_menu(hass, entry, "lucci_uc7216t")
        result = await _next(hass, result, {"next_step_id": "learn"})
        assert result["type"] is FlowResultType.SHOW_PROGRESS
        await asyncio.sleep(0.15)
        await hass.async_block_till_done()
        result = await _next(hass, result)
    assert result["type"] is FlowResultType.MENU and result["step_id"] == "learn_failed"
    result = await _next(hass, result, {"next_step_id": "manual"})
    assert result["type"] is FlowResultType.FORM


async def test_add_blind_new_random_address_pairs_and_persists_counter(hass, board, hass_storage):
    entry = await add_entry(hass, board)
    result = await _subentry(hass, entry, "blind")
    result = await _next(hass, result, {"name": "Study", "travel_up": 20, "travel_down": 18})
    result = await _next(hass, result, {"next_step_id": "new"})
    assert result["type"] is FlowResultType.FORM and result["step_id"] == "pair"
    result = await _next(hass, result, {"send_prog": True})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    request = board.requests[0]
    assert request["params"]["command"] == "prog" and request["params"]["counter"] == 0
    address = parse_hex(request["params"]["address"], 0xFFFFFF)
    assert 0 < address < 0xFFFFFF and address != 0
    assert hass_storage[STORAGE_KEY]["data"]["counters"][f"{address:06X}"] == 1
    sub = next(iter(entry.subentries.values()))
    assert sub.data == {"address": request["params"]["address"], "travel_up": 20.0, "travel_down": 18.0}
    await hass.async_block_till_done()
    assert hass.states.get("cover.study") is not None


async def test_add_blind_prog_failure_can_be_retried_or_skipped(hass, board, hass_storage, fast_bridge):
    entry = await add_entry(hass, board)
    board.respond = lambda req, n: {"ok": False, "error": "busy"}
    result = await _subentry(hass, entry, "blind")
    result = await _next(hass, result, {"name": "Study", "travel_up": 20, "travel_down": 20})
    result = await _next(hass, result, {"next_step_id": "new"})
    result = await _next(hass, result, {"send_prog": True})
    assert result["type"] is FlowResultType.FORM and result["errors"] == {"base": "prog_failed"}
    result = await _next(hass, result, {"send_prog": False})  # pair later with the button
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_import_existing_virtual_remote_resumes_after_its_counter(hass, board, hass_storage):
    entry = await add_entry(hass, board)
    result = await _subentry(hass, entry, "blind")
    result = await _next(hass, result, {"name": "Hall", "travel_up": 15, "travel_down": 15})
    result = await _next(hass, result, {"next_step_id": "import_remote"})
    assert (await _next(hass, result, {"address": "0x1000000", "counter": 5}))["errors"] == {"address": "invalid_address"}
    result = await _next(hass, result, {"address": "0xABCDEF", "counter": 41})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert hass_storage[STORAGE_KEY]["data"]["counters"]["ABCDEF"] == 42
    await hass.async_block_till_done()
    board.announce("online")  # the entry reloaded; the broker replays the retained status
    await hass.async_block_till_done()
    await hass.services.async_call("cover", "open_cover", {"entity_id": "cover.hall"}, blocking=True)
    assert board.requests[0]["params"]["counter"] == 42
    # a second blind cannot claim the same address
    result = await _subentry(hass, entry, "blind")
    result = await _next(hass, result, {"name": "Dup", "travel_up": 15, "travel_down": 15})
    result = await _next(hass, result, {"next_step_id": "import_remote"})
    result = await _next(hass, result, {"address": "0xabcdef", "counter": 0})
    assert result["type"] is FlowResultType.ABORT and result["reason"] == "already_configured"


async def test_import_never_lowers_an_existing_counter(hass, board, hass_storage):
    hass_storage[STORAGE_KEY] = {"version": 1, "minor_version": 1, "key": STORAGE_KEY, "data": {"counters": {"ABCDEF": 900}}}
    entry = await add_entry(hass, board)
    result = await _subentry(hass, entry, "blind")
    result = await _next(hass, result, {"name": "Hall", "travel_up": 15, "travel_down": 15})
    result = await _next(hass, result, {"next_step_id": "import_remote"})
    await _next(hass, result, {"address": "0xABCDEF", "counter": 3})
    assert hass_storage[STORAGE_KEY]["data"]["counters"]["ABCDEF"] == 900


async def test_reconfigure_blind_travel_times(hass, board, hass_storage):
    entry = await add_entry(hass, board, [{"subentry_type": "blind", "title": "Study", "unique_id": "0xABCDEF", "subentry_id": "b1",
                                          "data": {"address": "0xABCDEF", "travel_up": 10.0, "travel_down": 10.0}}])
    result = await entry.start_subentry_reconfigure_flow(hass, "b1")
    result = await _next(hass, result, {"travel_up": 30, "travel_down": 28})
    assert result["type"] is FlowResultType.ABORT and result["reason"] == "reconfigure_successful"
    await hass.async_block_till_done()
    assert entry.subentries["b1"].data["travel_up"] == 30.0


async def _gate_to_code_menu(hass, entry, name="Front gate"):
    result = await _subentry(hass, entry, "gate")
    assert result["type"] is FlowResultType.FORM
    result = await _next(hass, result, {"name": name})
    assert result["type"] is FlowResultType.MENU
    return result


async def test_add_gate_by_id_and_no_duplicates(hass, board):
    entry = await add_entry(hass, board)
    result = await _gate_to_code_menu(hass, entry)
    result = await _next(hass, result, {"next_step_id": "manual"})
    assert (await _next(hass, result, {"gate_id": "0x100000"}))["errors"] == {"gate_id": "invalid_gate_id"}
    result = await _next(hass, result, {"gate_id": "f00d1"})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert next(iter(entry.subentries.values())).data == {"gate_id": "0xF00D1"}
    assert hass.states.get("event.front_gate_opening") is not None
    result = await _gate_to_code_menu(hass, entry, name="Again")
    result = await _next(hass, result, {"next_step_id": "manual"})
    result = await _next(hass, result, {"gate_id": "0xF00D1"})
    assert result["type"] is FlowResultType.ABORT and result["reason"] == "already_configured"


async def test_learn_gate_from_opening(hass, board):
    entry = await add_entry(hass, board)
    result = await _gate_to_code_menu(hass, entry)
    result = await _next(hass, result, {"next_step_id": "learn"})
    assert result["type"] is FlowResultType.SHOW_PROGRESS
    board.rx("lucci_213280", {"remote_id": "0x46F3", "button": "SPEED3"})  # another protocol is ignored
    board.rx("gate_opening", {"id": "0x12345", "data": 8})
    await hass.async_block_till_done()
    result = await _next(hass, result)
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert next(iter(entry.subentries.values())).data["gate_id"] == "0x12345"


async def test_learn_gate_timeout_offers_retry_or_manual(hass, board):
    entry = await add_entry(hass, board)
    with patch.object(config_flow, "LEARN_TIMEOUT", 0.05):
        result = await _gate_to_code_menu(hass, entry)
        result = await _next(hass, result, {"next_step_id": "learn"})
        assert result["type"] is FlowResultType.SHOW_PROGRESS
        await asyncio.sleep(0.15)
        await hass.async_block_till_done()
        result = await _next(hass, result)
    assert result["type"] is FlowResultType.MENU and result["step_id"] == "learn_failed"
