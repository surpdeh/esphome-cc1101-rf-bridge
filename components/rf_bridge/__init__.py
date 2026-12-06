# SPDX-License-Identifier: GPL-3.0-or-later
"""rf_bridge: MQTT-driven RF modem for Lucci-compatible fans and RTS-compatible blinds (CC1101 + remote_*)."""

from esphome import automation, final_validate as fv
import esphome.codegen as cg
from esphome.components import cc1101, remote_base
import esphome.config_validation as cv
from esphome.const import CONF_ID, CONF_PAYLOAD
from esphome.core import CORE

CODEOWNERS = []
DEPENDENCIES = ["mqtt", "remote_transmitter"]
AUTO_LOAD = ["json", "remote_base"]

rf_bridge_ns = cg.esphome_ns.namespace("rf_bridge")
RFBridge = rf_bridge_ns.class_("RFBridge", cg.Component, remote_base.RemoteReceiverListener)
InjectAction = rf_bridge_ns.class_("InjectAction", automation.Action)

CONF_NODE = "node"
CONF_TOPIC_PREFIX = "topic_prefix"
CONF_MAX_QUEUE = "max_queue"
CONF_RX_MIN_INTERVAL = "rx_min_interval"
CONF_MAX_PAYLOAD = "max_payload"
CONF_RADIO_ID = "radio_id"
CONF_TRANSMITTER_ID = remote_base.CONF_TRANSMITTER_ID
CONF_RECEIVER_ID = remote_base.CONF_RECEIVER_ID
CONF_TOPIC = "topic"
CONF_FREQUENCIES = "frequencies"
CONF_RX = "rx"
CONF_LUCCI_UC7216T = "lucci_uc7216t"
CONF_LUCCI_213280 = "lucci_213280"
CONF_SOMFY_RTS = "somfy_rts"

MAX_QUEUE_LIMIT = 8  # kMaxQueue in bridge_core.h


def _topic_part(value):
    """One or more topic levels without wildcards, empty levels or a leading/trailing slash."""
    value = cv.string_strict(value)
    if not value or "+" in value or "#" in value or "\0" in value:
        raise cv.Invalid("must not be empty and must not contain '+', '#' or NUL")
    if value.startswith("/") or value.endswith("/") or "//" in value:
        raise cv.Invalid("must not start or end with '/' or contain '//'")
    return value


def _node_name(value):
    value = _topic_part(value)
    if "/" in value:
        raise cv.Invalid("the node name must be a single topic level (no '/')")
    return value


def _freq_key(name, default):
    return cv.Optional(name, default=default), cv.All(cv.frequency, cv.Range(min=300e6, max=928e6))


# Carriers in MHz. RTS-compatible blinds use 433.42; the Lucci remotes were seen near 433.98 (the receiver tolerates
# some offset, measure yours). `rx` is where the receiver listens between transmissions.
FREQUENCIES_SCHEMA = cv.Schema(
    dict(
        [
            _freq_key(CONF_LUCCI_UC7216T, "433.98MHz"),
            _freq_key(CONF_LUCCI_213280, "433.98MHz"),
            _freq_key(CONF_SOMFY_RTS, "433.42MHz"),
            _freq_key(CONF_RX, "433.98MHz"),
        ]
    )
)

CONFIG_SCHEMA = cv.Schema(
    {
        cv.GenerateID(): cv.declare_id(RFBridge),
        cv.Required(CONF_TRANSMITTER_ID): cv.use_id(remote_base.RemoteTransmitterBase),
        cv.Optional(CONF_RECEIVER_ID): cv.use_id(remote_base.RemoteReceiverBase),
        cv.Optional(CONF_RADIO_ID): cv.use_id(cc1101.CC1101Component),
        cv.Optional(CONF_FREQUENCIES): FREQUENCIES_SCHEMA,
        cv.Optional(CONF_NODE): _node_name,
        cv.Optional(CONF_TOPIC_PREFIX, default="rfbridge"): _topic_part,
        cv.Optional(CONF_MAX_QUEUE, default=4): cv.int_range(min=1, max=MAX_QUEUE_LIMIT),
        cv.Optional(CONF_RX_MIN_INTERVAL, default="500ms"): cv.All(
            cv.positive_time_period_milliseconds,
            cv.Range(max=cv.TimePeriod(milliseconds=60000)),
        ),
        cv.Optional(CONF_MAX_PAYLOAD, default=512): cv.int_range(min=64, max=2048),
    }
).extend(cv.COMPONENT_SCHEMA)


def _radio_settings(full_config, config):
    """Initial frequency (MHz) and output power (dBm) of the referenced cc1101, from its YAML config."""
    for conf in full_config.get("cc1101", []):
        if conf[CONF_ID] == config[CONF_RADIO_ID]:
            return conf["frequency"] / 1e6, conf["output_power"]
    return None


def _final_validate(config):
    if CONF_RADIO_ID in config and _radio_settings(fv.full_config.get(), config) is None:
        raise cv.Invalid(f"{CONF_RADIO_ID}: cc1101 configuration not found")
    if CONF_FREQUENCIES in config and CONF_RADIO_ID not in config:
        raise cv.Invalid(f"{CONF_FREQUENCIES} needs {CONF_RADIO_ID} (the cc1101 to retune)")
    return config


FINAL_VALIDATE_SCHEMA = _final_validate


async def to_code(config):
    var = cg.new_Pvariable(config[CONF_ID])
    await cg.register_component(var, config)

    tx = await cg.get_variable(config[CONF_TRANSMITTER_ID])
    cg.add(var.set_transmitter(tx))
    if CONF_RECEIVER_ID in config:
        rx = await cg.get_variable(config[CONF_RECEIVER_ID])
        cg.add(var.set_receiver(rx))
        # remote_base reserves one listener slot per registration (counted at code generation)
        remote_base.add_listener(rx, var)
    if CONF_RADIO_ID in config:
        radio = await cg.get_variable(config[CONF_RADIO_ID])
        freq_mhz, power_dbm = _radio_settings(CORE.config, config)
        cg.add_define("RF_BRIDGE_HAS_RADIO")
        cg.add(var.set_radio(radio, float(freq_mhz), float(power_dbm)))
        f = config.get(CONF_FREQUENCIES) or FREQUENCIES_SCHEMA({})
        cg.add(
            var.set_frequencies(
                *(float(f[k]) / 1e6 for k in (CONF_LUCCI_UC7216T, CONF_LUCCI_213280, CONF_SOMFY_RTS, CONF_RX))
            )
        )

    if CONF_NODE in config:
        cg.add(var.set_node(config[CONF_NODE]))
    # without `node`, the C++ side uses App.get_name() (it includes the MAC suffix when name_add_mac_suffix is set)
    cg.add(var.set_topic_prefix(config[CONF_TOPIC_PREFIX]))
    cg.add(var.set_max_queue(config[CONF_MAX_QUEUE]))
    cg.add(var.set_rx_min_interval(config[CONF_RX_MIN_INTERVAL]))
    cg.add(var.set_max_payload(config[CONF_MAX_PAYLOAD]))


INJECT_SCHEMA = cv.Schema(
    {
        cv.GenerateID(): cv.use_id(RFBridge),
        cv.Required(CONF_PAYLOAD): cv.templatable(cv.string_strict),
        cv.Optional(CONF_TOPIC, default="tx/set"): cv.one_of("tx/set", "config/set", lower=True),
    }
)


@automation.register_action("rf_bridge.inject", InjectAction, INJECT_SCHEMA, synchronous=True)
async def inject_to_code(config, action_id, template_arg, args):
    parent = await cg.get_variable(config[CONF_ID])
    var = cg.new_Pvariable(action_id, template_arg, parent)
    payload = await cg.templatable(config[CONF_PAYLOAD], args, cg.std_string)
    cg.add(var.set_payload(payload))
    cg.add(var.set_topic(config[CONF_TOPIC]))
    return var
