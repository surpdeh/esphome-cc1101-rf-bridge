"""Pure-Python checks of the contract mirror and the position tracker, against the shared vectors."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from custom_components.cc1101_rf_bridge.protocol import (
    RTS_COMMANDS,
    T213_BUTTONS,
    UC_BUTTONS,
    RequestError,
    parse_hex,
    rts_request,
    validate_request,
)
from custom_components.cc1101_rf_bridge.tracker import PositionTracker

VECTORS = Path(__file__).parents[1] / "vectors"


def _load(name):
    return json.loads((VECTORS / name).read_text())


@pytest.mark.parametrize("name", ["lucci_uc7216t.json", "lucci_213280.json", "somfy_rts.json"])
def test_every_valid_vector_is_accepted(name):
    data = _load(name)
    assert data["vectors"]
    for vector in data["vectors"]:
        proto, params = validate_request({"id": "x", "proto": vector["protocol"], "params": vector["params"]})
        assert proto == data["protocol"] and params == vector["params"]


def test_every_invalid_vector_is_rejected_with_the_firmware_code():
    cases = _load("invalid.json")["cases"]
    assert len(cases) > 100
    for case in cases:
        if "raw" in case:
            try:
                request = json.loads(case["raw"])
            except ValueError:
                assert case["expect_error"] == "bad_params", case["id"]
                continue
        else:
            request = case["request"]
        with pytest.raises(RequestError) as err:
            validate_request(request)
        assert err.value.code == case["expect_error"], case["id"]


def test_button_tables_match_the_vectors():
    seen = {"lucci_uc7216t": set(), "lucci_213280": set(), "somfy_rts": set()}
    for name, key in (("lucci_uc7216t.json", "button"), ("lucci_213280.json", "button"), ("somfy_rts.json", "command")):
        data = _load(name)
        for vector in data["vectors"]:
            seen[data["protocol"]].add(vector["params"][key])
    assert seen["lucci_uc7216t"] == set(UC_BUTTONS)
    assert seen["lucci_213280"] == set(T213_BUTTONS)
    assert seen["somfy_rts"] <= set(RTS_COMMANDS)


def test_rts_request_matches_vector_params():
    for vector in _load("somfy_rts.json")["vectors"]:
        p = vector["params"]
        built = rts_request(parse_hex(p["address"], 0xFFFFFF), p["counter"], p["command"], p.get("repeats"))
        assert built["params"]["counter"] == p["counter"]
        assert parse_hex(built["params"]["address"], 0xFFFFFF) == parse_hex(p["address"], 0xFFFFFF)
        validate_request({"id": "x", **built})


def test_tracker_open_close_and_partial():
    t = PositionTracker(10, 20, 0.0)
    t.start(+1, 100.0)
    assert t.position_at(105.0) == pytest.approx(50.0)
    assert t.position_at(200.0) == 100.0 and t.reached_end(110.0)
    assert t.stop(102.0) == pytest.approx(20.0)
    t.start(-1, 110.0)  # down takes 20 s for the full range: 5 %/s
    assert t.position_at(114.0) == pytest.approx(0.0)
    assert t.seconds_to(60.0, 200.0) is not None


def test_tracker_unknown_position_settles_at_the_end_stop():
    t = PositionTracker(10, 20)
    t.start(+1, 0.0)
    assert t.position_at(5.0) is None and not t.reached_end(5.0)
    assert t.reached_end(10.0)
    assert t.stop(11.0) == 100.0
    assert PositionTracker(10, 20).seconds_to(50.0, 0.0) is None
