"""Pure-Python view of the rf_bridge MQTT contract (no Home Assistant imports).

Mirrors docs/ARCHITECTURE.md section 3 and tests/vectors/SCHEMA.md. The shared
golden vectors are replayed against :func:`validate_request` in the tests, so this
module cannot drift from the firmware contract unnoticed.
"""

from __future__ import annotations

import re
from typing import Any

PROTO_UC7216T = "lucci_uc7216t"
PROTO_213280 = "lucci_213280"
PROTO_RTS = "somfy_rts"
PROTOCOLS = (PROTO_UC7216T, PROTO_213280, PROTO_RTS)
# Receive-only: the board decodes it and publishes rx messages, but it cannot transmit it (tx/set rejects it).
PROTO_GATE = "gate_opening"
GATE_DATA_OPENED = 8

UC_BUTTONS = ("HI", "MED", "LOW", "OFF", "LIGHT")
T213_BUTTONS = ("POWER", "LIGHT", "REVERSE", "SPEED1", "SPEED2", "SPEED3", "SPEED4", "SPEED5", "SPEED6")
RTS_COMMANDS = ("my", "stop", "up", "my+up", "down", "my+down", "up+down", "prog", "sun+flag", "flag")

# Speed buttons from slowest to fastest, per fan model.
UC_SPEEDS = ("LOW", "MED", "HI")
T213_SPEEDS = ("SPEED1", "SPEED2", "SPEED3", "SPEED4", "SPEED5", "SPEED6")

REPEATS_RANGE = {PROTO_UC7216T: (1, 60), PROTO_213280: (1, 60), PROTO_RTS: (0, 32)}

_HEX = re.compile(r"^0[xX][0-9a-fA-F]{1,8}$")
_DIP = re.compile(r"^[01]-[01]-[01]-[01]$")
_FIELDS = {
    PROTO_UC7216T: ({"dip", "button"}, {"repeats"}),
    PROTO_213280: ({"remote_id", "button"}, {"repeats"}),
    PROTO_RTS: ({"address", "counter", "command"}, {"repeats", "key"}),
}


class RequestError(ValueError):
    """A request the firmware would reject; ``code`` is the firmware error code."""

    def __init__(self, code: str, msg: str) -> None:
        super().__init__(msg)
        self.code = code


def _int(value: Any, name: str) -> int:
    if type(value) is not int:  # bool and float are rejected too
        raise RequestError("bad_params", f"{name} must be an integer")
    return value


def _hex(value: Any, name: str, maxval: int) -> int:
    if not isinstance(value, str) or not _HEX.match(value):
        raise RequestError("bad_params", f"{name} must be a 0x-prefixed hex string (1-8 digits)")
    number = int(value, 16)
    if number > maxval:
        raise RequestError("out_of_range", f"{name} out of range")
    return number


def validate_request(req: Any) -> tuple[str, dict[str, Any]]:
    """Mirror of the firmware's ``tx/set`` validation. Returns (proto, params)."""
    if not isinstance(req, dict):
        raise RequestError("bad_params", "request must be an object")
    rid = req.get("id")
    if not isinstance(rid, str) or not 1 <= len(rid) <= 64:
        raise RequestError("bad_params", "id must be a string of 1..64 characters")
    proto = req.get("proto")
    if not isinstance(proto, str):
        raise RequestError("bad_params", "proto must be a string")
    if proto not in PROTOCOLS:
        raise RequestError("unknown_protocol", proto)
    params = req.get("params")
    if not isinstance(params, dict):
        raise RequestError("bad_params", "params must be an object")
    required, optional = _FIELDS[proto]
    for key in params:
        if key not in required and key not in optional:
            raise RequestError("bad_params", f"unknown field {key}")
    for key in required:
        if key not in params:
            raise RequestError("bad_params", f"missing field {key}")
    if proto == PROTO_UC7216T:
        if not isinstance(params["dip"], str) or not _DIP.match(params["dip"]):
            raise RequestError("bad_params", "dip must look like 0-1-0-1")
    elif proto == PROTO_213280:
        _hex(params["remote_id"], "remote_id", 0xFFFFFFFF)
    else:
        _hex(params["address"], "address", 0xFFFFFFFF)
        _int(params["counter"], "counter")
        if not isinstance(params["command"], str):
            raise RequestError("bad_params", "command must be a string")
    if proto != PROTO_RTS and not isinstance(params["button"], str):
        raise RequestError("bad_params", "button must be a string")
    for key in ("repeats", "key"):
        if key in params:
            _int(params[key], key)
    if proto == PROTO_RTS:
        if params["command"] not in RTS_COMMANDS:
            raise RequestError("unknown_button", "unknown command")
    else:
        table = UC_BUTTONS if proto == PROTO_UC7216T else T213_BUTTONS
        if params["button"] not in table:
            raise RequestError("unknown_button", "unknown button")
    if proto == PROTO_213280:
        _hex(params["remote_id"], "remote_id", 0xFFFF)
    if proto == PROTO_RTS:
        _hex(params["address"], "address", 0xFFFFFF)
        if not 0 <= params["counter"] <= 0xFFFF:
            raise RequestError("out_of_range", "counter")
        if "key" in params and not 0 <= params["key"] <= 0xFF:
            raise RequestError("out_of_range", "key")
    low, high = REPEATS_RANGE[proto]
    if "repeats" in params and not low <= params["repeats"] <= high:
        raise RequestError("out_of_range", "repeats")
    return proto, dict(params)


# ---------------------------------------------------------------- code formatting / parsing
def valid_dip(value: str) -> bool:
    return isinstance(value, str) and bool(_DIP.match(value))


def format_remote_id(value: int) -> str:
    return f"0x{value:04X}"


def format_gate_id(value: int) -> str:
    return f"0x{value:05X}"


def format_address(value: int) -> str:
    return f"0x{value:06X}"


def parse_hex(value: str, maxval: int) -> int:
    """Parse ``0x...`` or bare hex; raises ValueError when malformed or too large."""
    text = value.strip()
    if text[:2].lower() == "0x":
        text = text[2:]
    if not 1 <= len(text) <= 8 or not re.fullmatch(r"[0-9a-fA-F]+", text):
        raise ValueError("not a hex number")
    number = int(text, 16)
    if number > maxval:
        raise ValueError("out of range")
    return number


# ---------------------------------------------------------------- request builders
def uc_request(dip: str, button: str, repeats: int | None = None) -> dict[str, Any]:
    params: dict[str, Any] = {"dip": dip, "button": button}
    if repeats is not None:
        params["repeats"] = repeats
    return {"proto": PROTO_UC7216T, "params": params}


def t213_request(remote_id: str, button: str, repeats: int | None = None) -> dict[str, Any]:
    params: dict[str, Any] = {"remote_id": remote_id, "button": button}
    if repeats is not None:
        params["repeats"] = repeats
    return {"proto": PROTO_213280, "params": params}


def rts_request(address: int, counter: int, command: str, repeats: int | None = None) -> dict[str, Any]:
    params: dict[str, Any] = {"address": format_address(address), "counter": counter, "command": command}
    if repeats is not None:
        params["repeats"] = repeats
    return {"proto": PROTO_RTS, "params": params}
