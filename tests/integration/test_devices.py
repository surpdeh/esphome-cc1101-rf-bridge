"""Entities against a fake board."""

from __future__ import annotations

import json
from datetime import timedelta

import pytest
from homeassistant.exceptions import HomeAssistantError
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.cc1101_rf_bridge.const import DOMAIN, STORAGE_KEY
from custom_components.cc1101_rf_bridge.storage import async_get_counters

from .conftest import BASE, add_entry
from pytest_homeassistant_custom_component.common import async_fire_mqtt_message

UC = {"subentry_type": "fan", "title": "Living room", "unique_id": "uc", "subentry_id": "uc1",
      "data": {"protocol": "lucci_uc7216t", "dip": "1-1-1-1", "light": True}}
T213 = {"subentry_type": "fan", "title": "Office", "unique_id": "t213", "subentry_id": "t2",
        "data": {"protocol": "lucci_213280", "remote_id": "0xF00D", "light": True}}
BLIND = {"subentry_type": "blind", "title": "Study", "unique_id": "b", "subentry_id": "b1",
         "data": {"address": "0xABCDEF", "travel_up": 10.0, "travel_down": 10.0}}

pytestmark = pytest.mark.usefixtures("mqtt_mock")


async def _call(hass, domain, service, entity_id, **data):
    await hass.services.async_call(domain, service, {"entity_id": entity_id, **data}, blocking=True)


async def test_uc_fan_speeds_off_and_light(hass, board):
    await add_entry(hass, board, [UC])
    assert hass.states.get("fan.living_room").state == "off"
    await _call(hass, "fan", "set_percentage", "fan.living_room", percentage=100)
    assert board.requests[-1]["params"] == {"dip": "1-1-1-1", "button": "HI"}
    assert hass.states.get("fan.living_room").attributes["percentage"] == 100
    await _call(hass, "fan", "set_percentage", "fan.living_room", percentage=34)
    assert board.buttons[-1] == "MED"
    await _call(hass, "fan", "turn_off", "fan.living_room")
    assert board.buttons[-1] == "OFF" and hass.states.get("fan.living_room").state == "off"
    await _call(hass, "fan", "turn_on", "fan.living_room")  # no speed given: the last one
    assert board.buttons[-1] == "MED"
    await _call(hass, "light", "turn_on", "light.living_room_light")
    await _call(hass, "light", "turn_on", "light.living_room_light")  # already on: no second toggle
    assert board.buttons.count("LIGHT") == 1
    await _call(hass, "light", "turn_off", "light.living_room_light")
    assert board.buttons.count("LIGHT") == 2 and hass.states.get("light.living_room_light").state == "off"


async def test_213280_power_is_a_toggle_and_direction(hass, board):
    await add_entry(hass, board, [T213])
    await _call(hass, "fan", "turn_off", "fan.office")  # believed off: nothing to toggle
    assert board.requests == []
    await _call(hass, "fan", "set_percentage", "fan.office", percentage=50)
    assert board.requests[-1]["params"] == {"remote_id": "0xF00D", "button": "SPEED3"}
    await _call(hass, "fan", "turn_off", "fan.office")
    assert board.buttons[-1] == "POWER"
    await _call(hass, "fan", "set_direction", "fan.office", direction="reverse")
    assert board.buttons[-1] == "REVERSE"
    assert hass.states.get("fan.office").attributes["direction"] == "reverse"
    await _call(hass, "fan", "set_direction", "fan.office", direction="reverse")
    assert board.buttons.count("REVERSE") == 1


async def test_failed_transmit_leaves_state_unchanged(hass, board, fast_bridge):
    await add_entry(hass, board, [UC])
    board.respond = lambda req, n: {"ok": False, "error": "out_of_range"}
    with pytest.raises(HomeAssistantError):
        await _call(hass, "fan", "set_percentage", "fan.living_room", percentage=100)
    assert len(board.requests) == 1  # a rejection is not retried
    assert hass.states.get("fan.living_room").state == "off"
    assert hass.states.get("sensor.rfbridge_test_last_transmit").state == "out_of_range"


async def test_rx_from_the_real_remote_corrects_state(hass, board):
    await add_entry(hass, board, [UC, T213])
    board.rx("lucci_uc7216t", {"dip": "1-1-1-1", "button": "LOW"})
    await hass.async_block_till_done()
    assert hass.states.get("fan.living_room").state == "on"
    assert hass.states.get("fan.living_room").attributes["percentage"] == 33
    board.rx("lucci_uc7216t", {"dip": "1-1-1-1", "button": "LIGHT"})
    await hass.async_block_till_done()
    assert hass.states.get("light.living_room_light").state == "on"
    board.rx("lucci_uc7216t", {"dip": "0-0-0-0", "button": "OFF"})  # someone else's fan
    board.rx("lucci_uc7216t", {"dip": "1-1-1-1", "button": "OFF"})
    await hass.async_block_till_done()
    assert hass.states.get("fan.living_room").state == "off"
    board.rx("lucci_213280", {"remote_id": "0xf00d", "button": "SPEED6"})
    board.rx("lucci_213280", {"remote_id": "0xF00D", "button": "REVERSE"})
    await hass.async_block_till_done()
    assert hass.states.get("fan.office").attributes["percentage"] == 100
    assert hass.states.get("fan.office").attributes["direction"] == "reverse"
    board.rx("lucci_213280", {"remote_id": "0xF00D", "button": "POWER"})
    await hass.async_block_till_done()
    assert hass.states.get("fan.office").state == "off"


async def test_rx_right_after_our_own_transmit_is_ignored(hass, board):
    await add_entry(hass, board, [UC])
    await _call(hass, "light", "turn_on", "light.living_room_light")
    board.rx("lucci_uc7216t", {"dip": "1-1-1-1", "button": "LIGHT"})  # our own frame heard back
    await hass.async_block_till_done()
    assert hass.states.get("light.living_room_light").state == "on"


async def test_offline_makes_entities_unavailable_and_refuses_commands(hass, board):
    await add_entry(hass, board, [UC, BLIND])
    assert hass.states.get("binary_sensor.rfbridge_test_connected").state == "on"
    assert hass.states.get("sensor.rfbridge_test_firmware_version").state == "0.1.0"
    async_fire_mqtt_message(hass, f"{BASE}/status", "offline", 1, False)
    await hass.async_block_till_done()
    for entity in ("fan.living_room", "light.living_room_light", "cover.study", "button.study_pair_prog"):
        assert hass.states.get(entity).state == "unavailable", entity
    assert hass.states.get("binary_sensor.rfbridge_test_connected").state == "off"
    counters = await async_get_counters(hass)
    before = counters.get(0xABCDEF)
    with pytest.raises(HomeAssistantError):
        await hass.async_add_executor_job(lambda: None) or await _bridge(hass).async_send_rts(0xABCDEF, "up")
    assert board.requests == [] and counters.get(0xABCDEF) == before  # nothing sent, counter untouched
    async_fire_mqtt_message(hass, f"{BASE}/status", "online", 1, False)
    await hass.async_block_till_done()
    assert hass.states.get("fan.living_room").state == "off"


def _bridge(hass):
    return hass.config_entries.async_entries(DOMAIN)[0].runtime_data.bridge


# ---------------------------------------------------------------------- blinds and counters
async def _seed(hass, hass_storage, counter=0, address="ABCDEF"):
    hass_storage[STORAGE_KEY] = {"version": 1, "minor_version": 1, "key": STORAGE_KEY,
                                 "data": {"counters": {address: counter}}}


async def test_counter_is_persisted_before_publish_and_increments(hass, board, hass_storage):
    await _seed(hass, hass_storage, 7)
    seen = []
    board.on_request = lambda req: seen.append(hass_storage[STORAGE_KEY]["data"]["counters"]["ABCDEF"])
    await add_entry(hass, board, [BLIND])
    await _call(hass, "cover", "open_cover", "cover.study")
    await _call(hass, "cover", "stop_cover", "cover.study")
    sent = [r["params"]["counter"] for r in board.requests]
    assert sent == [7, 8]
    assert seen == [8, 9]  # at publish time the stored "next" counter was already past the one sent
    assert board.requests[0]["params"] == {"address": "0xABCDEF", "counter": 7, "command": "up"}
    assert board.buttons == ["up", "stop"]


async def test_retry_reuses_the_counter_and_a_late_answer_counts(hass, board, hass_storage, fast_bridge):
    await _seed(hass, hass_storage, 40)
    await add_entry(hass, board, [BLIND])
    board.respond = lambda req, n: None if n == 1 else {"ok": True}  # first attempt lost
    await _call(hass, "cover", "close_cover", "cover.study")
    assert [r["params"]["counter"] for r in board.requests] == [40, 40]
    assert board.requests[0]["id"] != board.requests[1]["id"]
    assert hass_storage[STORAGE_KEY]["data"]["counters"]["ABCDEF"] == 41  # consumed once, not twice


async def test_busy_is_retried_with_the_same_counter(hass, board, hass_storage, fast_bridge):
    await _seed(hass, hass_storage, 1)
    await add_entry(hass, board, [BLIND])
    board.respond = lambda req, n: {"ok": False, "error": "busy"} if n < 3 else {"ok": True}
    await _call(hass, "cover", "open_cover", "cover.study")
    assert [r["params"]["counter"] for r in board.requests] == [1, 1, 1]


async def test_giving_up_never_reuses_a_counter_across_a_restart(hass, board, hass_storage, fast_bridge):
    await _seed(hass, hass_storage, 100)
    entry = await add_entry(hass, board, [BLIND])
    board.respond = lambda req, n: None  # the board never answers
    with pytest.raises(HomeAssistantError):
        await _call(hass, "cover", "open_cover", "cover.study")
    assert {r["params"]["counter"] for r in board.requests} == {100}
    # "restart": drop the in-memory store and reload everything from what was saved
    hass.data.pop(f"{DOMAIN}_counters")
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    board.announce("online")  # the broker replays the retained status to the new subscription
    await hass.async_block_till_done()
    board.respond = lambda req, n: {"ok": True}
    board.requests.clear()
    await _call(hass, "cover", "open_cover", "cover.study")
    assert board.requests[0]["params"]["counter"] == 101  # the lost one is skipped, never repeated


async def test_missing_counter_refuses_instead_of_guessing(hass, board, hass_storage):
    await add_entry(hass, board, [BLIND])  # no counter stored: storage lost
    with pytest.raises(HomeAssistantError, match="set_counter"):
        await _call(hass, "cover", "open_cover", "cover.study")
    assert board.requests == []
    await hass.services.async_call(DOMAIN, "set_counter", {"address": "0xabcdef", "counter": 500}, blocking=True)
    await _call(hass, "cover", "open_cover", "cover.study")
    assert board.requests[0]["params"]["counter"] == 500


async def test_skip_counter_service_for_backup_restore(hass, board, hass_storage):
    await _seed(hass, hass_storage, 10)
    await add_entry(hass, board, [BLIND])
    await hass.services.async_call(DOMAIN, "skip_counter", {"address": "0xABCDEF"}, blocking=True)
    assert hass_storage[STORAGE_KEY]["data"]["counters"]["ABCDEF"] == 26  # default +16
    await hass.services.async_call(DOMAIN, "skip_counter", {"address": "0xABCDEF", "amount": 4}, blocking=True)
    await _call(hass, "cover", "open_cover", "cover.study")
    assert board.requests[0]["params"]["counter"] == 30
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(DOMAIN, "skip_counter", {"address": "0x111111"}, blocking=True)


async def test_counter_wraps_at_16_bits(hass, board, hass_storage):
    await _seed(hass, hass_storage, 0xFFFF)
    await add_entry(hass, board, [BLIND])
    await _call(hass, "cover", "open_cover", "cover.study")
    await _call(hass, "cover", "stop_cover", "cover.study")
    assert [r["params"]["counter"] for r in board.requests] == [0xFFFF, 0]


async def test_future_storage_version_is_refused_not_overwritten(hass, board, hass_storage):
    hass_storage[STORAGE_KEY] = {"version": 99, "minor_version": 1, "key": STORAGE_KEY, "data": {"counters": {"ABCDEF": 5}}}
    entry = await add_entry(hass, board, [BLIND])
    from homeassistant.config_entries import ConfigEntryState

    assert entry.state is ConfigEntryState.SETUP_ERROR
    assert hass_storage[STORAGE_KEY]["data"] == {"counters": {"ABCDEF": 5}}


@pytest.mark.parametrize("data", [{"counters": []}, {"counters": {"zz": 1}}, {"counters": {"ABCDEF": 70000}}, {"counters": {"ABCDEF": True}}])
async def test_malformed_storage_is_refused(hass, board, hass_storage, data):
    hass_storage[STORAGE_KEY] = {"version": 1, "minor_version": 1, "key": STORAGE_KEY, "data": data}
    from homeassistant.config_entries import ConfigEntryState

    assert (await add_entry(hass, board, [BLIND])).state is ConfigEntryState.SETUP_ERROR


async def test_cover_position_tracking_and_set_position(hass, board, hass_storage, freezer):
    await _seed(hass, hass_storage, 0)
    await add_entry(hass, board, [BLIND])
    assert hass.states.get("cover.study").attributes.get("current_position") is None
    await _call(hass, "cover", "close_cover", "cover.study")
    assert hass.states.get("cover.study").state == "closing"
    freezer.tick(timedelta(seconds=12))  # past the 10 s travel time
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert hass.states.get("cover.study").state == "closed"
    assert hass.states.get("cover.study").attributes["current_position"] == 0
    board.requests.clear()
    await hass.services.async_call("cover", "set_cover_position", {"entity_id": "cover.study", "position": 40}, blocking=True)
    assert board.buttons == ["up"] and hass.states.get("cover.study").state == "opening"
    freezer.tick(timedelta(seconds=4))  # 40 % of 10 s
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert board.buttons == ["up", "stop"]
    state = hass.states.get("cover.study")
    assert state.state == "open" and state.attributes["current_position"] == 40


async def test_set_position_with_unknown_position_is_refused(hass, board, hass_storage):
    await _seed(hass, hass_storage, 0)
    await add_entry(hass, board, [BLIND])
    with pytest.raises(HomeAssistantError, match="unknown"):
        await hass.services.async_call("cover", "set_cover_position", {"entity_id": "cover.study", "position": 40}, blocking=True)
    assert board.requests == []


async def test_prog_button_sends_prog(hass, board, hass_storage):
    await _seed(hass, hass_storage, 0)
    await add_entry(hass, board, [BLIND])
    await hass.services.async_call("button", "press", {"entity_id": "button.study_pair_prog"}, blocking=True)
    assert board.requests[0]["params"] == {"address": "0xABCDEF", "counter": 0, "command": "prog"}


async def test_requests_are_valid_per_the_firmware_contract(hass, board, hass_storage):
    from custom_components.cc1101_rf_bridge.protocol import validate_request

    await _seed(hass, hass_storage, 3)
    await add_entry(hass, board, [UC, T213, BLIND])
    await _call(hass, "fan", "set_percentage", "fan.living_room", percentage=100)
    await _call(hass, "fan", "set_percentage", "fan.office", percentage=100)
    await _call(hass, "cover", "open_cover", "cover.study")
    assert len(board.requests) == 3
    for request in board.requests:
        validate_request(request)
        json.dumps(request)


GATE = {"subentry_type": "gate", "title": "Front gate", "unique_id": "gate_opening:0xF00D1", "subentry_id": "g1",
        "data": {"gate_id": "0xF00D1"}}


async def test_gate_event_fires_only_for_its_own_opening(hass, board):
    await add_entry(hass, board, [GATE])
    entity_id = "event.front_gate_opening"
    state = hass.states.get(entity_id)
    assert state is not None and state.state == "unknown"
    board.rx("gate_opening", {"id": "0x12345", "data": 8})  # another detector
    board.rx("gate_opening", {"id": "0xF00D1", "data": 4})  # not the "opened" code
    board.rx("lucci_213280", {"remote_id": "0xF00D", "button": "POWER"})
    await hass.async_block_till_done()
    assert hass.states.get(entity_id).state == "unknown"
    board.rx("gate_opening", {"id": "0xf00d1", "data": 8})
    await hass.async_block_till_done()
    state = hass.states.get(entity_id)
    assert state.state != "unknown" and state.attributes["event_type"] == "opened"
    assert state.attributes["id"] == "0xF00D1"
    assert board.requests == []  # receive only: nothing is ever transmitted for a gate


async def test_gate_event_unavailable_when_bridge_offline(hass, board):
    await add_entry(hass, board, [GATE])
    async_fire_mqtt_message(hass, f"{BASE}/status", "offline", 1, False)
    await hass.async_block_till_done()
    assert hass.states.get("event.front_gate_opening").state == "unavailable"
