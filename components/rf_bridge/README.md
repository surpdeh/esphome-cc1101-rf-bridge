# rf_bridge (ESPHome external component)

Turns an ESPHome board with a CC1101 into a stateless RF modem driven by JSON over MQTT: it transmits Lucci-remote-compatible
ceiling fan frames and RTS-compatible blind frames, and publishes frames heard from real remotes. All device codes and rolling
counters live in Home Assistant, none on the board. The message contract is in [../../docs/ARCHITECTURE.md](../../docs/ARCHITECTURE.md)
section 3; request fields and ranges are in [../../tests/vectors/SCHEMA.md](../../tests/vectors/SCHEMA.md).

Needs ESPHome 2026.11 or newer (written against 2026.11.2), the `mqtt` component (the `api` component is not needed and not used),
`remote_transmitter`, and optionally `remote_receiver` and `cc1101`. ESP8266 (Arduino) is the main target; the ESP32 configuration validates
and builds too.

```yaml
external_components:
  - source: github://surpdeh/esphome-cc1101-rf-bridge   # or: {type: local, path: components}
    components: [rf_bridge]

mqtt:
  broker: !secret mqtt_broker
  username: !secret mqtt_username
  password: !secret mqtt_password
  discovery: false

rf_bridge:
  transmitter_id: rf_tx
  receiver_id: rf_rx       # optional: publish frames heard from real remotes
  radio_id: radio          # optional: lets config/set change frequency and power
```

Full working files (wiring, CC1101, transmitter/receiver settings, runtime MQTT settings) are [../../examples/esp8266-d1-mini.yaml](../../examples/esp8266-d1-mini.yaml) and [../../examples/esp32-devkit.yaml](../../examples/esp32-devkit.yaml); setup is in [../../docs/CONFIGURATION.md](../../docs/CONFIGURATION.md).
The transmitter must switch the CC1101 with `on_transmit: cc1101.begin_tx` and `on_complete: cc1101.begin_rx`, with `carrier_duty_percent: 100`.

## Options

| Option | Default | Meaning |
|---|---|---|
| `transmitter_id` | required | the `remote_transmitter` to send with |
| `receiver_id` | none | a `remote_receiver`; enables `rx` publishing. Use `idle: 5ms`, `filter: 100us`, `tolerance: 25%` |
| `radio_id` | none | the `cc1101`; enables per-protocol frequencies, runtime `freq_mhz` / `power_dbm` and reports them in `info` (initial power is read from the YAML) |
| `frequencies` | see right | needs `radio_id`. Carrier per protocol and for the receiver: `lucci_uc7216t` 433.98MHz, `lucci_213280` 433.98MHz, `somfy_rts` 433.42MHz, `rx` 433.98MHz (where the receiver listens between transmissions) |
| `node` | the ESPHome name (`App.get_name()`, includes the MAC suffix if `name_add_mac_suffix` is set) | node level of the topics |
| `topic_prefix` | `rfbridge` | first topic levels (may contain `/`) |
| `max_queue` | 4 (1..8) | requests held at once, including the one being transmitted; a further request is answered `busy` |
| `rx_min_interval` | 500ms (max 60s) | identical received frames closer together than this are published once; a held button repeats its frame every few tens of ms and is published once |
| `max_payload` | 512 (64..2048) | longer payloads are rejected with `too_large` |

A request is at most 63 frames for the Lucci remotes (`repeats` 60: about 1.5 s for `lucci_uc7216t`, 2.2 s for `lucci_213280`) and at
most 33 frames for RTS (about 140 ms each, 4.6 s at `repeats` 32; `prog` uses 16 repeats, about 2.4 s). It is sent a frame at a time (below).

## Topics

Base: `<topic_prefix>/<node>` (default `rfbridge/<node>`).

| Topic | Dir | QoS / retain | Payload |
|---|---|---|---|
| `<base>/status` | out | 1, retained | `online` (birth) / `offline` (last will) |
| `<base>/info` | out | 1, retained | `{"version","protocols","freq_mhz"?:{<protocol>:MHz},"rx_freq_mhz"?,"power_dbm"?,"rx"?}`, published on every MQTT connect and after a successful `config/set` |
| `<base>/tx/set` | in | 1 | transmit request |
| `<base>/tx/result` | out | 1, not retained | `{"id","ok":true,"frames":N,"ms":M}` when the sequence has been sent, or `{"id","ok":false,"error":...}` |
| `<base>/rx` | out | 0, not retained | `{"proto","params":{...},"ts_ms"}` |
| `<base>/config/set` | in | 1 | `{"id"?,"rx"?:bool,"freq_mhz"?:number,"power_dbm"?:number}` |
| `<base>/config/result` | out | 1, not retained | `{"id"?,"ok":true,"freq_mhz"?,"power_dbm"?,"rx"?}` or `{"id"?,"ok":false,"error"}` |

Errors: `bad_params`, `unknown_protocol`, `unknown_button`, `out_of_range` (as in the vectors), `busy` (queue full), `too_large`, and for
`config/set` also `unsupported`. `tx/result` is also sent for rejected requests, with the request `id` if it had a valid one (string of 1..64
bytes). A malformed payload that has no usable id gets a result without `id`. `ms` is the time from the start of the sequence to the end of its
last frame (queue waiting time is not included).

`config/set`: `rx:false` mutes `rx` publishing (the receiver keeps running); `freq_mhz` (300-348, 387-464, 779-928) and `power_dbm` (-30..11)
call the `cc1101` component's runtime setters (`set_frequency`, `set_output_power`). They need `radio_id`, are refused with `busy` while a
transmission is queued, and are not persisted: a reboot returns to the YAML values. `freq_mhz` here is one number: it sets the carrier of
every protocol and of the receiver at once (a bench override). Without `radio_id` they answer `unsupported`.

## Frequency per protocol

The three protocols use different carriers (RTS-compatible blinds 433.42 MHz; the Lucci remotes about 433.98 MHz in the owner's proof of
concept, a 433.92 MHz test frame also decoded in the spike). With `radio_id`, the radio is tuned to the `rx` frequency at start, and the
component retunes it **once per request**, before the first frame, only if the protocol's frequency differs from the current one
(1 kHz resolution). After the request, if nothing else is queued and a receiver is configured, it retunes back to `rx`; otherwise it
stays where it is. The `cc1101` setter goes through IDLE, writes FREQ, and returns to RX with calibration; `begin_tx` / `begin_rx` then
run around every frame as before. Consequence: while the bridge listens on `rx`, it cannot hear remotes on the other carrier (the 203 kHz
filter is narrower than the 560 kHz spacing). Verified on a bench board with an RTL-SDR: the retune settles before the first frame of the next request and the two carriers
are 559.7 kHz apart as planned. Not yet verified: that real blinds and fans respond at these exact frequencies.

## Availability: will and birth messages

`rf_bridge` sets the MQTT last will (`offline`) and birth message (`online`), both retained, QoS 1, on `<base>/status` from its `setup()`,
replacing whatever the `mqtt:` block configures, so no YAML is needed for this. It does not change `mqtt: topic_prefix`, `log_topic` or
discovery; set `discovery: false` (HA is not discovering anything from this firmware) and, to keep logs off the broker, `log_topic: null`.

## How transmission works

1. `tx/set` is parsed with ESPHome's JSON helper (ArduinoJson) into a flat request, validated by the protocol library (no
   transmission on any error), and put into a bounded FIFO. A full queue answers `busy` immediately.
2. `loop()` sends exactly one frame per iteration through `remote_transmitter` (blocking only for that frame: about 24 ms for
   `lucci_uc7216t`, 36 ms for `lucci_213280`, 140 ms for an RTS frame), then returns, so Wi-Fi, MQTT and the watchdog keep running between frames. Requests are executed in order.
3. When the last frame of a request has been sent, `tx/result` is published. A request is never aborted halfway.
4. Reception is muted while a request is being sent and for 300 ms afterwards (the radio hears itself and switches back to RX).

No pairing state, counters or addresses are kept on the board. A power cut loses the queue (HA times out and retries with the same counter).

## Receiving

With `receiver_id`, every burst from the `remote_receiver` goes through the protocol decoders. Published: complete frames with a known
button and a valid Somfy checksum. Dropped: truncated frames, bad checksums, unknown codes, Lucci "release" frames. RSSI is not reported
(not available from `remote_receiver`).

## Injecting requests without a network

`handle_message(topic_suffix, payload, len)` is what the MQTT callbacks call, and the same entry point is exposed as an action. Results
are logged (INFO, one line per request) and published if MQTT is connected, so a `tx/set` request can be exercised by a timer with the
network unplugged:

```yaml
interval:
  - interval: 60s
    then:
      - rf_bridge.inject:
          payload: '{"id":"selftest","proto":"lucci_uc7216t","params":{"dip":"1-0-1-0","button":"OFF","repeats":1}}'
          # topic: config/set    # optional, default tx/set
```

`payload` is templatable (a lambda returning `std::string` works).

## Layout

ESPHome copies only files that sit directly in a component directory, so everything is flat here.

| Files | Content |
|---|---|
| `__init__.py`, `automation.h`, `rf_bridge.h/.cpp` | config schema, `rf_bridge.inject` action, ESPHome glue (MQTT, transmitter, receiver, radio) |
| `bridge_core.h/.cpp` | queue, one-frame-per-tick sequencer, rx filter and debounce, config validation, JSON text builders (pure C++) |
| `json_request.h` | ArduinoJson to request mapping (header only, tested on the host with ArduinoJson) |
| `common.h`, `params.*`, `lucci_*`, `somfy_rts.*`, `protocols.*` | protocol library, see [PROTOCOLS.md](PROTOCOLS.md) |

Host tests: `tests/firmware/run.sh` (set `ARDUINOJSON_DIR` to an ArduinoJson `src` directory to include the JSON mapping test).

## Wiring (Wemos D1 mini, E07-M1101D / CC1101 module)

SCK GPIO14, MISO GPIO12, MOSI GPIO13, CSN GPIO15, GDO0 GPIO5 (transmit data in), GDO2 GPIO4 (receive data out); 3.3 V only.
Transmit power defaults low in the examples; check your country's rules for 433 MHz.

## Limitations

* `remote_transmitter` bit-bangs the pulses on ESP8266, so timing jitter is about 6 us (measured in the spike) and a frame blocks the loop for its whole duration.
* `cc1101.begin_tx` / `begin_rx` run around every frame (the transmitter triggers them per `send`), adding a radio recalibration
  and a loop pass between frames. Measured with an RTL-SDR: every frame period is longer than nominal by about 2.4 ms for the Lucci
  protocols (24.26 ms -> 26.6 ms, +9.6 %; 36.05 -> 38.5 ms, +7 %) and 2.9 ms for RTS (+2 %); pulse widths inside a frame are exact. The inter-frame
  gap grows from 11.8 to 14.2 ms (uc7216t). Whether real receivers tolerate that is to be confirmed with real fans.
* RX of real remotes has not yet been verified with hardware.
* Frequency and power changes at runtime depend on the `cc1101` component's setters and are not persisted.
