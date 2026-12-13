"""Config flow: add a bridge (config entry); add fans and blinds (subentries)."""

from __future__ import annotations

import asyncio
import logging
import re
import secrets
from typing import Any

import voluptuous as vol

from homeassistant.components import mqtt
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    ConfigSubentryFlow,
    SubentryFlowResult,
)
from homeassistant.const import CONF_NAME
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.selector import (
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
)

from .const import (
    CONF_ADDRESS,
    CONF_DIP,
    CONF_GATE_ID,
    CONF_LIGHT,
    CONF_NODE,
    CONF_PROTOCOL,
    CONF_REMOTE_ID,
    CONF_TRAVEL_DOWN,
    CONF_TRAVEL_UP,
    DEFAULT_TRAVEL_TIME,
    DOMAIN,
    SUBENTRY_BLIND,
    SUBENTRY_FAN,
    SUBENTRY_GATE,
    TOPIC_PREFIX,
)
from .protocol import (
    PROTO_213280,
    PROTO_GATE,
    PROTO_UC7216T,
    format_address,
    format_gate_id,
    format_remote_id,
    parse_hex,
    valid_dip,
)
from .remote import canonical_code
from .storage import async_get_counters

_LOGGER = logging.getLogger(__name__)

_NODE = re.compile(r"^[A-Za-z0-9_-]{1,32}$")
PROBE_TIMEOUT = 5.0
LEARN_TIMEOUT = 60.0

_TRAVEL = NumberSelector(NumberSelectorConfig(min=1, max=300, step=0.5, unit_of_measurement="s", mode=NumberSelectorMode.BOX))


class RFBridgeConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            node = user_input[CONF_NODE].strip()
            if not _NODE.match(node):
                errors[CONF_NODE] = "invalid_node"
            else:
                await self.async_set_unique_id(node)
                self._abort_if_unique_id_configured()
                try:
                    await mqtt.async_wait_for_mqtt_client(self.hass)
                except HomeAssistantError:
                    return self.async_abort(reason="mqtt_unavailable")
                status = await _probe(self.hass, node)
                if status == "online":
                    return self.async_create_entry(title=node, data={CONF_NODE: node})
                errors["base"] = "bridge_offline" if status else "no_response"
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema({vol.Required(CONF_NODE, default="rfbridge-01"): str}),
            errors=errors,
        )

    @classmethod
    @callback
    def async_get_supported_subentry_types(cls, config_entry: ConfigEntry) -> dict[str, type[ConfigSubentryFlow]]:
        return {SUBENTRY_FAN: FanSubentryFlow, SUBENTRY_BLIND: BlindSubentryFlow, SUBENTRY_GATE: GateSubentryFlow}


async def _probe(hass: HomeAssistant, node: str) -> str | None:
    """The retained ``status`` of a bridge, or None if nothing arrives."""
    future: asyncio.Future[str] = hass.loop.create_future()

    @callback
    def got(msg: mqtt.ReceiveMessage) -> None:
        if not future.done():
            payload = msg.payload if isinstance(msg.payload, str) else msg.payload.decode(errors="replace")
            future.set_result(payload.strip())

    unsub = await mqtt.async_subscribe(hass, f"{TOPIC_PREFIX}/{node}/status", got, qos=1)
    try:
        async with asyncio.timeout(PROBE_TIMEOUT):
            return await future
    except TimeoutError:
        return None
    finally:
        unsub()


class _DeviceFlow(ConfigSubentryFlow):
    def _bridge(self):
        return self._get_entry().runtime_data.bridge

    def _entry_loaded(self) -> bool:
        return getattr(self._get_entry(), "runtime_data", None) is not None


class FanSubentryFlow(_DeviceFlow):
    """Add a fan: model, then its code by hand or by pressing a button on its remote."""

    def __init__(self) -> None:
        super().__init__()
        self._name = ""
        self._protocol = PROTO_UC7216T
        self._light = True
        self._learn_task: asyncio.Task[dict[str, Any]] | None = None
        self._learned: dict[str, Any] | None = None

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        if not self._entry_loaded():
            return self.async_abort(reason="bridge_not_loaded")
        if user_input is not None:
            self._name = user_input[CONF_NAME].strip()
            self._protocol = user_input[CONF_PROTOCOL]
            self._light = user_input[CONF_LIGHT]
            return await self.async_step_code()
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_NAME): str,
                    vol.Required(CONF_PROTOCOL, default=PROTO_UC7216T): SelectSelector(
                        SelectSelectorConfig(
                            options=[PROTO_UC7216T, PROTO_213280],
                            translation_key="fan_model",
                            mode=SelectSelectorMode.DROPDOWN,
                        )
                    ),
                    vol.Required(CONF_LIGHT, default=True): bool,
                }
            ),
        )

    async def async_step_code(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        return self.async_show_menu(step_id="code", menu_options=["manual", "learn"])

    async def async_step_learn_failed(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        return self.async_show_menu(step_id="learn_failed", menu_options=["learn", "manual"])

    async def async_step_manual(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        errors: dict[str, str] = {}
        field = CONF_DIP if self._protocol == PROTO_UC7216T else CONF_REMOTE_ID
        if user_input is not None:
            raw = user_input[field].strip()
            try:
                if self._protocol == PROTO_UC7216T:
                    if not valid_dip(raw):
                        raise ValueError
                    code = raw
                else:
                    code = format_remote_id(parse_hex(raw, 0xFFFF))
            except ValueError:
                errors[field] = "invalid_dip" if self._protocol == PROTO_UC7216T else "invalid_remote_id"
            else:
                return self._finish(code)
        default = "0-0-0-0" if self._protocol == PROTO_UC7216T else ""
        return self.async_show_form(
            step_id="manual",
            data_schema=vol.Schema({vol.Required(field, default=default): str}),
            errors=errors,
        )

    async def async_step_learn(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        if self._learn_task is None:
            # eager: the rx listener is registered before the user can press a button
            self._learn_task = self.hass.async_create_task(
                self._bridge().async_wait_rx(self._protocol, LEARN_TIMEOUT), eager_start=True
            )
        if not self._learn_task.done():
            return self.async_show_progress(
                step_id="learn", progress_action="learn", progress_task=self._learn_task
            )
        task, self._learn_task = self._learn_task, None
        try:
            self._learned = task.result()
        except (TimeoutError, asyncio.CancelledError):
            self._learned = None
        return self.async_show_progress_done(next_step_id="learned")

    async def async_step_learned(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        if self._learned is None:
            return await self.async_step_learn_failed()
        try:
            code = canonical_code(self._protocol, self._learned["params"])
        except (KeyError, ValueError):
            self._learned = None
            return await self.async_step_learn_failed()
        return self._finish(code)

    def _finish(self, code: str) -> SubentryFlowResult:
        data = {CONF_PROTOCOL: self._protocol, CONF_LIGHT: self._light}
        data[CONF_DIP if self._protocol == PROTO_UC7216T else CONF_REMOTE_ID] = code
        key = CONF_DIP if self._protocol == PROTO_UC7216T else CONF_REMOTE_ID
        for subentry in self._get_entry().subentries.values():
            if subentry.data.get(CONF_PROTOCOL) == self._protocol and subentry.data.get(key) == code:
                return self.async_abort(reason="already_configured")
        return self.async_create_entry(title=self._name, data=data, unique_id=f"{self._protocol}:{code}")


class GateSubentryFlow(_DeviceFlow):
    """Add an opening detector (gate sensor): its 20-bit id by hand, or learned by opening the gate."""

    def __init__(self) -> None:
        super().__init__()
        self._name = ""
        self._learn_task: asyncio.Task[dict[str, Any]] | None = None
        self._learned: dict[str, Any] | None = None

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        if not self._entry_loaded():
            return self.async_abort(reason="bridge_not_loaded")
        if user_input is not None:
            self._name = user_input[CONF_NAME].strip()
            return await self.async_step_code()
        return self.async_show_form(step_id="user", data_schema=vol.Schema({vol.Required(CONF_NAME): str}))

    async def async_step_code(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        return self.async_show_menu(step_id="code", menu_options=["manual", "learn"])

    async def async_step_manual(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                return self._finish(format_gate_id(parse_hex(user_input[CONF_GATE_ID], 0xFFFFF)))
            except ValueError:
                errors[CONF_GATE_ID] = "invalid_gate_id"
        return self.async_show_form(
            step_id="manual", data_schema=vol.Schema({vol.Required(CONF_GATE_ID): str}), errors=errors
        )

    async def async_step_learn(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        if self._learn_task is None:
            # eager: the rx listener is registered before the gate can be opened
            self._learn_task = self.hass.async_create_task(
                self._bridge().async_wait_rx(PROTO_GATE, LEARN_TIMEOUT), eager_start=True
            )
        if not self._learn_task.done():
            return self.async_show_progress(step_id="learn", progress_action="learn", progress_task=self._learn_task)
        task, self._learn_task = self._learn_task, None
        try:
            self._learned = task.result()
        except (TimeoutError, asyncio.CancelledError):
            self._learned = None
        return self.async_show_progress_done(next_step_id="learned")

    async def async_step_learned(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        try:
            if self._learned is None:
                raise ValueError
            code = format_gate_id(parse_hex(str(self._learned["params"]["id"]), 0xFFFFF))
        except (KeyError, ValueError):
            self._learned = None
            return self.async_show_menu(step_id="learn_failed", menu_options=["learn", "manual"])
        return self._finish(code)

    async def async_step_learn_failed(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        return self.async_show_menu(step_id="learn_failed", menu_options=["learn", "manual"])

    def _finish(self, code: str) -> SubentryFlowResult:
        for subentry in self._get_entry().subentries.values():
            if subentry.subentry_type == SUBENTRY_GATE and subentry.data.get(CONF_GATE_ID) == code:
                return self.async_abort(reason="already_configured")
        return self.async_create_entry(title=self._name, data={CONF_GATE_ID: code}, unique_id=f"{PROTO_GATE}:{code}")


class BlindSubentryFlow(_DeviceFlow):
    """Add a blind with a new random virtual remote, or import an existing virtual remote."""

    def __init__(self) -> None:
        super().__init__()
        self._name = ""
        self._travel_up = DEFAULT_TRAVEL_TIME
        self._travel_down = DEFAULT_TRAVEL_TIME
        self._address: int | None = None

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        if not self._entry_loaded():
            return self.async_abort(reason="bridge_not_loaded")
        if user_input is not None:
            self._name = user_input[CONF_NAME].strip()
            self._travel_up = float(user_input[CONF_TRAVEL_UP])
            self._travel_down = float(user_input[CONF_TRAVEL_DOWN])
            return await self.async_step_source()
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_NAME): str,
                    vol.Required(CONF_TRAVEL_UP, default=DEFAULT_TRAVEL_TIME): _TRAVEL,
                    vol.Required(CONF_TRAVEL_DOWN, default=DEFAULT_TRAVEL_TIME): _TRAVEL,
                }
            ),
        )

    async def async_step_source(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        return self.async_show_menu(step_id="source", menu_options=["new", "import_remote"])

    async def async_step_new(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        """Generate a random 24-bit address with counter 0, then offer to send PROG."""
        counters = await async_get_counters(self.hass)
        if self._address is None:
            used = {parse_hex(s.data[CONF_ADDRESS], 0xFFFFFF) for s in self._all_blinds()}
            while True:
                candidate = secrets.randbelow(0xFFFFFF - 1) + 1
                if candidate not in counters and candidate not in used:
                    break
            self._address = candidate
            await counters.async_ensure(candidate, 0)
        return await self.async_step_pair()

    async def async_step_pair(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        errors: dict[str, str] = {}
        assert self._address is not None
        if user_input is not None:
            if user_input["send_prog"]:
                try:
                    await self._bridge().async_send_rts(self._address, "prog")
                except HomeAssistantError as err:
                    _LOGGER.warning("PROG failed: %s", err)
                    errors["base"] = "prog_failed"
            if not errors:
                return self._finish()
        return self.async_show_form(
            step_id="pair",
            data_schema=vol.Schema({vol.Required("send_prog", default=True): bool}),
            errors=errors,
        )

    async def async_step_import_remote(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                address = parse_hex(user_input[CONF_ADDRESS], 0xFFFFFF)
            except ValueError:
                errors[CONF_ADDRESS] = "invalid_address"
            else:
                if address in {parse_hex(s.data[CONF_ADDRESS], 0xFFFFFF) for s in self._all_blinds()}:
                    return self.async_abort(reason="already_configured")
                counters = await async_get_counters(self.hass)
                # The remote's current counter has already been used; resume just after it.
                await counters.async_ensure(address, (int(user_input["counter"]) + 1) & 0xFFFF)
                self._address = address
                return self._finish()
        return self.async_show_form(
            step_id="import_remote",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_ADDRESS): str,
                    vol.Required("counter", default=0): NumberSelector(
                        NumberSelectorConfig(min=0, max=0xFFFF, step=1, mode=NumberSelectorMode.BOX)
                    ),
                }
            ),
            errors=errors,
        )

    def _all_blinds(self):
        return [s for e in self.hass.config_entries.async_entries(DOMAIN) for s in e.subentries.values()
                if s.subentry_type == SUBENTRY_BLIND]

    def _finish(self) -> SubentryFlowResult:
        assert self._address is not None
        return self.async_create_entry(
            title=self._name,
            data={
                CONF_ADDRESS: format_address(self._address),
                CONF_TRAVEL_UP: self._travel_up,
                CONF_TRAVEL_DOWN: self._travel_down,
            },
            unique_id=format_address(self._address),
        )

    async def async_step_reconfigure(self, user_input: dict[str, Any] | None = None) -> SubentryFlowResult:
        subentry = self._get_reconfigure_subentry()
        if user_input is not None:
            return self.async_update_and_abort(
                self._get_entry(),
                subentry,
                data_updates={
                    CONF_TRAVEL_UP: float(user_input[CONF_TRAVEL_UP]),
                    CONF_TRAVEL_DOWN: float(user_input[CONF_TRAVEL_DOWN]),
                },
            )
        return self.async_show_form(
            step_id="reconfigure",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_TRAVEL_UP, default=subentry.data[CONF_TRAVEL_UP]): _TRAVEL,
                    vol.Required(CONF_TRAVEL_DOWN, default=subentry.data[CONF_TRAVEL_DOWN]): _TRAVEL,
                }
            ),
        )
