"""Optimistic model of a Lucci-compatible fan remote (fan, light and direction share it)."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from homeassistant.core import CALLBACK_TYPE, callback

from .bridge import RFBridge
from .protocol import (
    PROTO_213280,
    PROTO_UC7216T,
    T213_SPEEDS,
    UC_SPEEDS,
    format_remote_id,
    parse_hex,
    t213_request,
    uc_request,
)


class LucciRemote:
    """State is optimistic: the fans are one way. Frames heard from a real remote correct it."""

    def __init__(self, bridge: RFBridge, protocol: str, code: str, has_light: bool) -> None:
        self.bridge = bridge
        self.protocol = protocol
        self.code = code  # canonical dip "1-0-1-0" or remote id "0x46F3"
        self.has_light = has_light
        self.speeds = UC_SPEEDS if protocol == PROTO_UC7216T else T213_SPEEDS
        self.is_on = False
        self.speed: str | None = None  # a name from self.speeds while on
        self.light_on = False
        self.reversed = False
        self._last_speed = self.speeds[len(self.speeds) // 2 - (1 if len(self.speeds) % 2 == 0 else 0)]
        self._listeners: list[CALLBACK_TYPE] = []
        self._key = f"{protocol}:{code}"

    @property
    def supports_direction(self) -> bool:
        return self.protocol == PROTO_213280

    @property
    def default_speed(self) -> str:
        return self._last_speed

    @callback
    def async_add_listener(self, update: CALLBACK_TYPE) -> CALLBACK_TYPE:
        self._listeners.append(update)

        @callback
        def remove() -> None:
            if update in self._listeners:
                self._listeners.remove(update)

        return remove

    def _changed(self) -> None:
        for update in list(self._listeners):
            update()

    async def _press(self, button: str) -> None:
        if self.protocol == PROTO_UC7216T:
            request = uc_request(self.code, button)
        else:
            request = t213_request(self.code, button)
        await self.bridge.async_transmit(request, echo_key=self._key)

    # ------------------------------------------------------------------ commands
    async def async_set_speed(self, speed: str) -> None:
        await self._press(speed)
        self._apply_speed(speed)
        self._changed()

    async def async_turn_off(self) -> None:
        if self.protocol == PROTO_UC7216T:
            await self._press("OFF")  # explicit off: safe to send whatever we believe
        elif self.is_on:
            await self._press("POWER")  # toggle: only when we believe the fan is on
        else:
            return
        self.is_on = False
        self.speed = None
        self._changed()

    async def async_set_light(self, on: bool) -> None:
        if on == self.light_on:
            return
        await self._press("LIGHT")  # toggle on both models
        self.light_on = on
        self._changed()

    async def async_set_reversed(self, reverse: bool) -> None:
        if reverse == self.reversed:
            return
        await self._press("REVERSE")
        self.reversed = reverse
        self._changed()

    # ------------------------------------------------------------------ state from the real remote
    def _apply_speed(self, speed: str) -> None:
        self.is_on = True
        self.speed = speed
        self._last_speed = speed

    @callback
    def async_handle_rx(self, msg: dict[str, Any]) -> None:
        if msg.get("proto") != self.protocol:
            return
        params = msg.get("params")
        if not isinstance(params, dict) or not self._matches(params):
            return
        if self.bridge.recently_transmitted(self._key):
            return
        button = params.get("button")
        if button in self.speeds:
            self._apply_speed(button)
        elif button == "OFF":
            self.is_on, self.speed = False, None
        elif button == "POWER":
            if self.is_on:
                self.is_on, self.speed = False, None
            else:
                self._apply_speed(self._last_speed)
        elif button == "LIGHT":
            self.light_on = not self.light_on
        elif button == "REVERSE":
            self.reversed = not self.reversed
        else:
            return
        self._changed()

    def _matches(self, params: dict[str, Any]) -> bool:
        if self.protocol == PROTO_UC7216T:
            return params.get("dip") == self.code
        try:
            return parse_hex(str(params.get("remote_id")), 0xFFFF) == parse_hex(self.code, 0xFFFF)
        except ValueError:
            return False


def canonical_code(protocol: str, params: dict[str, Any]) -> str:
    """The stored identity of a remote from an rx message's params."""
    if protocol == PROTO_UC7216T:
        return str(params["dip"])
    return format_remote_id(parse_hex(str(params["remote_id"]), 0xFFFF))
