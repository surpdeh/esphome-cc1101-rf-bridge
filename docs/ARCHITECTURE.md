# Architecture

Diagrams are [Mermaid](https://mermaid.js.org/) and render on GitHub.

## 1. Principle: who owns what

| Concern | Owner | Why |
|---|---|---|
| RF timing, framing, Manchester/scramble/checksum, repeats | **Microcontroller** (firmware) | Needs microsecond timing and a hardware radio |
| Fan DIP switches / remote IDs, blind addresses, **rolling counters**, pairing, entity state | **Home Assistant** (custom integration, stored in HA's `.storage`, included in HA backups) | Survives reflashing or replacing the board; one place to back up |
| Transport, availability (LWT), delivery | **MQTT broker** | Existing infrastructure; decouples the two sides |

The microcontroller is a **stateless RF modem**: it receives "transmit this frame with these parameters" and answers "done" or "failed".

## 2. System context (components, protocols)

```mermaid
flowchart LR
  subgraph Devices["Controlled devices (433 MHz)"]
    FAN["Ceiling fans<br/>Lucci-compatible remotes<br/>(OOK, fixed code)"]
    BLIND["Blinds / awnings<br/>RTS-compatible<br/>(OOK, rolling code)"]
    REM["Original handheld remotes"]
  end

  subgraph MCU["Microcontroller: ESP8266 + CC1101 (ESPHome firmware)"]
    RF["CC1101 radio<br/>async OOK, GDO0 TX / GDO2 RX"]
    FW["rf_bridge firmware<br/>protocol encoders/decoders"]
  end

  BROKER[("MQTT broker<br/>(Mosquitto)")]

  subgraph HA["Home Assistant"]
    INT["cc1101_rf_bridge integration<br/>device model + storage"]
    ENT["Entities: fan, light, cover"]
    UI["Dashboards, automations, voice"]
  end

  UI --> ENT --> INT
  INT <-- "MQTT (TCP 1883), JSON messages" --> BROKER
  BROKER <-- "MQTT, Wi-Fi" --> FW
  FW <-- "SPI + 2 GPIO" --> RF
  RF -- "433 MHz OOK TX" --> FAN
  RF -- "433.42 MHz OOK TX" --> BLIND
  REM -. "433 MHz, heard by RX" .-> RF
```

Protocols on each link:

| Link | Protocol |
|---|---|
| HA ⇄ broker ⇄ firmware | MQTT 3.1.1, JSON payloads, QoS 1 for commands, retained for status and info |
| Firmware ⇄ CC1101 | SPI (configuration) plus GDO0/GDO2 pins as asynchronous serial data (raw pulse timings) |
| CC1101 ⇄ fan | OOK PWM-style frames (see section 5) |
| CC1101 ⇄ blind | RTS: OOK, Manchester, 56-bit scrambled frame with rolling code (see section 5) |

## 3. MQTT contract

Base topic: `rfbridge/<node>` where `<node>` is the device name chosen when flashing (for example `rfbridge-01`).

| Topic | Direction | Retained | Payload |
|---|---|---|---|
| `rfbridge/<node>/status` | fw → HA | yes (LWT) | `online` / `offline` |
| `rfbridge/<node>/info` | fw → HA | yes | `{"version":"0.1.0","protocols":["lucci_uc7216t","lucci_213280","somfy_rts"],"freq_mhz":{"lucci_uc7216t":433.98,"lucci_213280":433.98,"somfy_rts":433.42},"rx_freq_mhz":433.98,"power_dbm":-20,"rx":true}` (`freq_mhz`/`rx_freq_mhz`/`power_dbm` only if the component knows the radio, `rx` only if a receiver is configured; republished after a `config/set`) |
| `rfbridge/<node>/tx/set` | HA → fw | no (QoS 1) | transmit request (below) |
| `rfbridge/<node>/tx/result` | fw → HA | no | `{"id":"…","ok":true,"frames":3,"ms":420}` or `{"id":"…","ok":false,"error":"busy"}` |
| `rfbridge/<node>/rx` | fw → HA | no | decoded frame from a real remote (below). Used for state tracking and "learn" |
| `rfbridge/<node>/config/set` | HA → fw | no (QoS 1) | `{"id":"c1","rx":true,"freq_mhz":433.42,"power_dbm":-10}` (`freq_mhz` is a single number applied to all protocols and the receiver): runtime settings (all keys optional but at least one; `id` optional; not persisted, a reboot restores the YAML values) |
| `rfbridge/<node>/config/result` | fw → HA | no | `{"id":"c1","ok":true,"freq_mhz":{...as in info},"rx_freq_mhz":433.42,"power_dbm":-10,"rx":true}` or `{"id":"c1","ok":false,"error":"unsupported"}` |

Transmit requests (`tx/set`). `id` is a unique string chosen by HA and echoed in the result.

```jsonc
// Lucci fan with DIP switches (12-bit frame)
{"id":"a1","proto":"lucci_uc7216t","params":{"dip":"0-0-0-1","button":"HI"}}      // HI MED LOW OFF LIGHT

// Lucci 213280 (no DIP, 16-bit remote id + button)
{"id":"a2","proto":"lucci_213280","params":{"remote_id":"0x46F3","button":"SPEED3"}}  // POWER LIGHT REVERSE SPEED1..6

// RTS-compatible blind. HA supplies the counter; HA has already persisted it
{"id":"a3","proto":"somfy_rts","params":{"address":"0xABCDEF","counter":1234,"command":"up","repeats":2}}  // up down my (alias stop) prog ...
```

Optional `repeats`: for `lucci_uc7216t` the number of button frames (default 20, 1..60), followed by 3 fixed release frames; for `lucci_213280` the number of frames (default 15, 1..60); for `somfy_rts` the number of repeat frames after the first (default 2, 0..32; `prog` uses 16). Optional `key` (0..255) for `somfy_rts` overrides the default key byte. Names are case-sensitive and unknown fields are rejected. Exact rules: [tests/vectors/SCHEMA.md](../tests/vectors/SCHEMA.md).

Received frame (`rx`):

```json
{"proto":"lucci_uc7216t","params":{"dip":"0-0-0-1","button":"HI"},"ts_ms":123456789}
{"proto":"gate_opening","params":{"id":"0xF00D1","data":8},"ts_ms":123456790}
```

`gate_opening` (opening detector) is receive only: `tx/set` rejects it as `unknown_protocol`, and it is not listed in `info.protocols`. The sensor sends only when the gate opens; `data` 8 means "opened", other values are not published.

`ts_ms` is the firmware uptime in ms (wraps after about 49 days). `rssi` (dBm) is only present if the firmware can read it; the current component cannot (ESPHome's `remote_receiver` does not report it), so it is omitted. Only complete, checksum-valid frames with a known button are published. Truncated frames, Somfy frames with a bad checksum, unknown codes and the Lucci release frames are dropped, and repeats of the same frame within `rx_min_interval` are published once (a held button gives one message).

The firmware validates every field and rejects anything else with `ok:false` and an `error` of `bad_params`, `unknown_protocol`, `unknown_button` (button or command name not in the protocol's table) or `out_of_range`; `busy` is added when the queue is full (the capacity, `max_queue`, counts the request being transmitted), `too_large` when the payload exceeds `max_payload`. `config/set` adds `unsupported` (frequency/power without a `radio_id`, or `rx:true` without a receiver) and answers `busy` for frequency/power changes while a transmission is queued. Nothing is transmitted on error. The `id` in a result is echoed only when the request had a valid id (a string of 1..64 bytes); otherwise it is omitted.

## 4. Message flows

### 4.1 Fan command (fixed code)

```mermaid
sequenceDiagram
  actor U as User
  participant HA as HA fan entity
  participant I as Integration
  participant B as MQTT broker
  participant F as Firmware
  participant R as CC1101
  participant D as Fan

  U->>HA: set speed HIGH
  HA->>I: async_set_percentage(100)
  I->>I: look up stored DIP / remote id, map speed to button HI
  I->>B: tx/set {id, lucci_uc7216t, dip, HI} (QoS 1)
  B->>F: tx/set
  F->>F: validate, encode frame, queue
  F->>R: raw OOK pulses, ~15-20 repeats
  R-->>D: 433 MHz frames
  F->>B: tx/result {id, ok:true}
  B->>I: tx/result
  I->>HA: update optimistic state (speed=HIGH)
```

Fan remotes are one-way, so state is **optimistic**. If the RX path hears the real remote, the integration corrects its state from `rx` messages.

### 4.2 Blind command (rolling code)

```mermaid
sequenceDiagram
  participant HA as HA cover entity
  participant I as Integration
  participant S as HA storage
  participant B as MQTT broker
  participant F as Firmware
  participant D as Blind

  HA->>I: open_cover
  I->>S: counter = counter + 1, save immediately
  S-->>I: saved
  I->>B: tx/set {id, somfy_rts, address, counter, up} (QoS 1)
  B->>F: tx/set
  F->>F: build and scramble frame
  F-->>D: first frame + repeat frames
  F->>B: tx/result {id, ok}
  I->>HA: start time-based position tracking
```

Counter rules: HA increments and **persists before** publishing (at most one counter is wasted if the send fails; receivers accept counters a little ahead). If a result is missing, HA may retry with the same counter. A duplicate frame is the same thing as a normal RTS repeat.

### 4.3 Pairing a virtual remote with a blind (HA service)

```mermaid
sequenceDiagram
  actor U as User
  participant I as Integration (config flow)
  participant F as Firmware
  participant D as Blind
  U->>I: add blind, name, generates random 24-bit address, counter 0
  Note over U,D: hold PROG on a paired remote until the blind jogs
  U->>I: press "Pair"
  I->>F: tx/set {somfy_rts, command: prog, repeats 16}
  F-->>D: PROG frames
  D-->>U: blind jogs: learned
```

### 4.4 Learning an existing fan remote's code

```mermaid
sequenceDiagram
  actor U as User
  participant I as Integration (config flow)
  participant F as Firmware
  U->>I: add fan, "learn from remote"
  U->>F: press any button on the fan's remote
  F->>I: rx {proto, params:{dip or remote_id}}
  I->>I: store code in HA; no manual entry needed
```

### 4.5 Boot and recovery

```mermaid
sequenceDiagram
  participant F as Firmware
  participant B as MQTT broker
  participant I as Integration
  F->>B: connect (LWT = offline)
  F->>B: status = online, info {...} (retained)
  B->>I: status online
  I->>I: entities become available
  Note over F,I: firmware holds no pairing state, so a reflash or replaced board needs no restore
```

## 5. RF protocols (summary; full detail in the protocol docs when written)

| Protocol | Frequency | Frame |
|---|---|---|
| `lucci_uc7216t` | 433.98 MHz (default, configurable; confirm per remote) | sync pulse, 12 bits: `1 AAAA 0 BBBBBB` (4 DIP bits, one-hot button), unit T≈337 µs, bit 0 = 2T low + 1T high, bit 1 = 1T low + 2T high, ~35T gap, repeated ~20 times |
| `lucci_213280` | 433.98 MHz (default, configurable; confirm per remote) | sync pulse, 24 bits: 16-bit remote ID + 8-bit button code, T≈350 µs, ~10.5 ms gap, repeated ~15 times |
| `somfy_rts` | 433.42 MHz | wakeup, hardware sync, software sync, 56 Manchester bits at 640 µs half-bit: key, command+checksum, 16-bit rolling counter, 24-bit address; bytes XOR-scrambled; repeat frames while the button is held |
| `gate_opening` (receive only) | about 433.85 MHz, 325 kHz filter | 24 bits: 20-bit unit id + 4-bit data (8 = opened), T≈490 µs, bit 0 = 1T high + 3T low, bit 1 = 3T high + 1T low, then a 1T sync pulse and ~31T gap; ~20 identical frames per opening, no counter or checksum |


All of them are OOK, so the CC1101 runs in async serial mode with the data on GDO0 (TX) and GDO2 (RX). The firmware retunes the radio once per request to the protocol's carrier (`frequencies:` option of `rf_bridge`) and back to the receive frequency when idle.

## 6. Software module architecture

```mermaid
flowchart TB
  subgraph FWR["Firmware (ESPHome external components, C++)"]
    direction TB
    MQ["rf_bridge: MQTT handler<br/>parse, validate, queue, publish results"]
    Q["TX scheduler<br/>one frame per loop() so Wi-Fi and WDT keep running"]
    P["protocol library (pure C++, no ESPHome dependency)<br/>lucci_uc7216t, lucci_213280, somfy_rts<br/>encode(params) → pulses; decode(pulses) → params"]
    RXH["RX decoder<br/>pulses from remote_receiver → rx messages"]
    ESPH["ESPHome: cc1101, remote_transmitter, remote_receiver, mqtt, wifi (captive portal), ota"]
    MQ --> Q --> P
    P --> ESPH
    ESPH --> RXH --> MQ
  end

  subgraph HAI["Home Assistant custom integration (Python): cc1101_rf_bridge"]
    direction TB
    CF["config_flow: add bridge, add fan, add blind, learn, pair"]
    ST["storage (HA Store): devices, DIP/IDs, addresses, counters"]
    BR["bridge client: MQTT publish/subscribe, id correlation, retries, availability"]
    EN["entities: fan, light, cover (time-based position), button (PROG)"]
    CF --> ST
    EN --> ST
    EN --> BR
  end

  BR <-- "MQTT contract (section 3)" --> MQ
```

Repository layout (planned):

```
components/rf_bridge/            # ESPHome external component
                                 # protocol library (common.h, params.*, lucci_*, somfy_rts.*, protocols.*) and
                                 # bridge_core.* are pure C++, unit-tested on the host; rf_bridge.* is the ESPHome glue.
                                 # Flat on purpose: ESPHome only copies files directly inside a component directory
custom_components/cc1101_rf_bridge/   # Home Assistant integration (HACS-installable)
tests/
  vectors/                       # golden frames shared by firmware and integration tests
  firmware/                      # host-side C++ tests
  integration/                   # pytest-homeassistant-custom-component
examples/                        # example ESPHome YAML, example HA setup
docs/
```

## 7. Failure modes

| Failure | Behaviour |
|---|---|
| Firmware offline | LWT sets `offline`; HA marks entities unavailable; commands are not queued blindly |
| Result never arrives | HA times out, marks the command failed, and may retry with the same counter |
| HA restarts mid-command | Counter was persisted first; at worst one counter is skipped |
| Board replaced or reflashed | No state lost (state is in HA) |
| HA storage lost, restored from backup | Counter may be behind; HA applies a "skip ahead" (for example +16) on restore, a documented recovery step |
| Radio interference or missed frame | Fans: optimistic state may be wrong (use RX tracking); blinds: re-send |
| Concurrent commands | Firmware answers `busy` or queues a small bounded FIFO; HA serialises per bridge |
