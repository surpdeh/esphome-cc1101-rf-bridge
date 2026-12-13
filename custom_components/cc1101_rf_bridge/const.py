"""Constants for the CC1101 RF bridge integration."""

DOMAIN = "cc1101_rf_bridge"

TOPIC_PREFIX = "rfbridge"

CONF_NODE = "node"

SUBENTRY_FAN = "fan"
SUBENTRY_BLIND = "blind"
SUBENTRY_GATE = "gate"

CONF_PROTOCOL = "protocol"
CONF_DIP = "dip"
CONF_REMOTE_ID = "remote_id"
CONF_ADDRESS = "address"
CONF_GATE_ID = "gate_id"
CONF_LIGHT = "light"
CONF_TRAVEL_UP = "travel_up"
CONF_TRAVEL_DOWN = "travel_down"

DEFAULT_TRAVEL_TIME = 25.0

STORAGE_KEY = f"{DOMAIN}.counters"
STORAGE_VERSION = 1

# Counters are advanced by this much by the documented "restored from a backup" recovery.
DEFAULT_SKIP_AHEAD = 16

SERVICE_SET_COUNTER = "set_counter"
SERVICE_SKIP_COUNTER = "skip_counter"
