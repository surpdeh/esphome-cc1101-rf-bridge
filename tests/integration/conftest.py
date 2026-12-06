"""Fixtures: a fake rf_bridge board on top of the MQTT mock."""

from __future__ import annotations

import json
from collections.abc import Callable, Generator
from typing import Any
from unittest.mock import patch

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_mqtt_message

from custom_components.cc1101_rf_bridge.const import CONF_NODE, DOMAIN

NODE = "rfbridge-test"
BASE = f"rfbridge/{NODE}"


class FakeBoard:
    """Answers tx/set like the firmware does; tests can make it drop or reject requests."""

    def __init__(self, hass) -> None:
        self.hass = hass
        self.requests: list[dict[str, Any]] = []
        self.on_request: Callable[[dict[str, Any]], None] | None = None
        self.respond: Callable[[dict[str, Any], int], dict[str, Any] | None] = lambda req, n: {"ok": True, "frames": 3, "ms": 100}

    def announce(self, status: str = "online") -> None:
        if status == "online":
            async_fire_mqtt_message(self.hass, f"{BASE}/info", json.dumps({"version": "0.1.0", "protocols": ["lucci_uc7216t"], "rx": True}), 1, True)
        async_fire_mqtt_message(self.hass, f"{BASE}/status", status, 1, True)

    def rx(self, proto: str, params: dict[str, Any]) -> None:
        async_fire_mqtt_message(self.hass, f"{BASE}/rx", json.dumps({"proto": proto, "params": params, "ts_ms": 1}))

    async def publish(self, hass, topic, payload, qos=0, retain=False, *args, **kwargs) -> None:
        if topic != f"{BASE}/tx/set":
            return
        req = json.loads(payload)
        self.requests.append(req)
        if self.on_request:
            self.on_request(req)
        answer = self.respond(req, len(self.requests))
        if answer is not None:
            async_fire_mqtt_message(hass, f"{BASE}/tx/result", json.dumps({"id": req["id"], **answer}))

    @property
    def buttons(self) -> list[str]:
        return [r["params"].get("button") or r["params"].get("command") for r in self.requests]


@pytest.fixture(autouse=True)
def _enable_custom_integrations(enable_custom_integrations: None) -> None:
    return None


@pytest.fixture
def board(hass) -> Generator[FakeBoard]:
    fake = FakeBoard(hass)
    with patch("custom_components.cc1101_rf_bridge.bridge.async_publish", side_effect=fake.publish):
        yield fake


@pytest.fixture
def fast_bridge() -> Generator[None]:
    with (
        patch("custom_components.cc1101_rf_bridge.bridge.RFBridge.tx_timeout", 0.2),
        patch("custom_components.cc1101_rf_bridge.bridge.RFBridge.busy_delay", 0.0),
    ):
        yield


async def add_entry(hass, board: FakeBoard, subentries=()) -> MockConfigEntry:
    from homeassistant.config_entries import ConfigSubentryData

    entry = MockConfigEntry(
        domain=DOMAIN,
        data={CONF_NODE: NODE},
        unique_id=NODE,
        title=NODE,
        subentries_data=[ConfigSubentryData(**s) for s in subentries],
    )
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    board.announce("online")  # the broker replays retained messages once the integration has subscribed
    await hass.async_block_till_done()
    return entry
