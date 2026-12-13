# Home Assistant integration

`custom_components/cc1101_rf_bridge` is the Home Assistant half of the bridge. It stores every fan code, blind address and rolling counter, and talks to the board over MQTT ([contract](ARCHITECTURE.md#3-mqtt-contract)). Needs Home Assistant 2025.3 or newer (it uses config subentries) and the MQTT integration.

> Status: implemented and tested against a fake board (42 tests, see below). **Not yet tried on a real Home Assistant, broker or blind.**

## Install

Copy `custom_components/cc1101_rf_bridge` into your Home Assistant `custom_components/` folder (or add this repository to HACS as a custom repository), restart, then **Settings > Devices & services > Add integration > CC1101 RF Bridge**.

## Add the bridge

Enter the node name of the board (the part after `rfbridge/` in its topics). The flow subscribes to `rfbridge/<node>/status` and only continues if the board reports `online`. The bridge appears as a device with diagnostics: *Connected*, *Firmware version* (its attributes list protocols, frequencies and power) and *Last transmit* (`ok`, or the firmware error such as `busy`).

Fans, blinds and opening detectors are **subentries** of the bridge: use **Add fan** / **Add blind** / **Add opening detector** on the bridge entry.

## Fans

| Model | Entities | Notes |
|---|---|---|
| `lucci_uc7216t` (4 DIP switches) | `fan.<name>` with 3 speeds (LOW, MED, HI), `light.<name>_light` | OFF is an explicit button |
| `lucci_213280` (16-bit remote id) | `fan.<name>` with 6 speeds, direction, `light.<name>_light` | POWER, LIGHT and REVERSE are **toggles** |

The code is entered by hand (DIP as `1-0-0-1`, left to right as printed, ON = 1; remote id as `0x46F3`) or **learned**: choose *Learn from the remote*, press any button on the real remote, and the bridge's receiver supplies the code (needs `rx` enabled on the board, and for the 433.92 MHz carrier the receive frequency set to the remote's).

Fan state is **optimistic**: the remotes are one way. The entities show `assumed_state`. Frames heard from the real remote correct the state; frames heard within 3 s after our own transmission for the same fan are ignored so an echo cannot flip a toggle twice. For the 213280, *turn off* only sends POWER when Home Assistant believes the fan is on; if the model is out of step, set a speed once to resynchronise.

## Opening detectors (gate sensors)

A 433 MHz gate-opening sensor (protocol `gate_opening`, receive only) transmits when the gate **opens** and sends nothing when it closes. It is therefore an **event entity** (`event.<name>_opening`, event type `opened`), not an open/closed sensor: use it as an automation trigger (for example, *When event.front_gate_opening fires*). Nothing is ever transmitted for it.

*Add opening detector* asks for a name, then the detector's 20-bit ID (hex such as `0xF00D1`) by hand or **learned**: choose *Learn by opening the gate* and open the gate (or trigger the sensor). The bridge must receive near 433.85 MHz with a wide filter, see [CONFIGURATION.md](CONFIGURATION.md#opening-detector-gate-sensor-receive-setup). One opening is reported once, however many frames the sensor repeats.

## Blinds

Each blind is a **virtual remote**: a random 24-bit address and a rolling counter that Home Assistant owns. Never enter the address of a real handheld remote (it would desynchronise that remote).

*Add blind* asks for the name and the full-travel times (used to estimate the position), then either:

- **Create a new virtual remote**: a random address with counter 0. Hold PROG on a paired remote until the blind jogs, then submit the *Pair* step to send PROG from Home Assistant. You can untick it and use the **Pair (PROG)** button entity later.
- **Import an existing virtual remote**: enter its address and current counter; Home Assistant resumes at counter + 1 and never lowers a counter it already has.

The cover supports open, close, stop and set position. Position is a time-based estimate (100 = open): it is unknown after a fresh install until the blind has run to an end stop once, then restored across restarts. Change the times with **Reconfigure** on the blind.

### Counters

- Stored in `.storage/cc1101_rf_bridge.counters`, keyed by address, so removing and re-adding a blind never reuses a counter.
- Each command takes the next counter and **saves it before publishing**. A crash or a lost reply wastes at most one counter, never reuses one. A retry after a lost reply uses the same counter (a duplicate frame is an ordinary RTS repeat).
- Counters wrap at 16 bits. The firmware keeps no state.
- If the counter for an address is missing (storage lost), commands are refused with an error instead of guessing. If the storage file is malformed or from a newer version, the integration refuses to load and leaves the file untouched.

### Restoring Home Assistant from a backup

A restored counter can be behind what the blind last saw, and the blind then ignores commands. Advance it:

- Action `cc1101_rf_bridge.skip_counter` with `address` (for example `0xABCDEF`) and optionally `amount` (default 16, receivers accept counters a little ahead). Repeat with a larger amount until the blind responds.
- Or `cc1101_rf_bridge.set_counter` with an exact `counter` (also creates a missing one).

If a blind still ignores you after a large skip, pair the virtual remote again with PROG.

## Delivery and availability

Requests use QoS 1 and a unique `id`; the matching `tx/result` is awaited for 8 s. A lost result is retried (up to 3 attempts, same counter, new `id`; a late answer to an earlier attempt still counts); a `busy` result is retried after 0.5 s; any other error (the firmware rejected the request) is reported at once. Requests are serialised per bridge. When the board reports `offline` (LWT) all its entities become unavailable and commands are refused rather than queued.

## Tests

```sh
python3 -m venv .venv && . .venv/bin/activate     # Python 3.13 for current Home Assistant
pip install -r requirements_test.txt
pytest                                             # tests/integration
```

They use `pytest-homeassistant-custom-component` with a fake board that answers `tx/set` like the firmware. The shared golden vectors are replayed too: every valid and invalid request in `tests/vectors/` goes through the integration's copy of the firmware validation, so the two cannot drift apart. CI (`hassfest`, HACS validation) is plan item 3.
