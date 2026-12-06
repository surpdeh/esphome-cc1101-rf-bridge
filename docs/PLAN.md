# Implementation plan

Goal: control Lucci-remote-compatible ceiling fans and RTS-compatible blinds from Home Assistant, through MQTT, via an ESP8266 (Wemos D1 mini, CP210x) + CC1101. Reusable by other enthusiasts. Architecture: [ARCHITECTURE.md](ARCHITECTURE.md).

## Progress (updated 2026-12-07)

| Plan item | Status | Notes |
|---|---|---|
| 1.1 Spike (ESPHome + CC1101 on ESP8266) | **Done: GO** | TX verified with an RTL-SDR; runtime MQTT settings prototype |
| 1.2 Golden vectors | **Done** | 475 valid + 170 invalid vectors, cross-checked against the owner's POC |
| 1.3 Protocol library (C++) | **Done** | Allocation-free, host tests incl. sanitizers and fuzz (226k checks) |
| 1.4 `rf_bridge` component | **Done** | Compiles for ESP8266 and ESP32; queue, one frame per loop, MQTT contract, RX decode |
| 1.5 Examples and docs | **Done** | Per-protocol frequencies, runtime MQTT package, security profiles, `docs/CONFIGURATION.md` |
| 1.6 Bench tests and soak | **Done (automated subset)** | See below and [BENCH-TESTS.md](BENCH-TESTS.md) |
| First real device (fan, `lucci_213280`) | **Works** at +10 dBm; no response at -10 dBm | |
| Real blinds, uc7216t fans, RX of real remotes | Not yet tested | Needs virtual-remote PROG pairing and DIP patterns |
| Captive portal, real MQTT broker, web UI, OTA | Not yet tested | Board has only run without network |
| 2 Home Assistant integration | **Done against a fake board** | `custom_components/cc1101_rf_bridge`, 42 tests, [HOME-ASSISTANT.md](HOME-ASSISTANT.md). Untested on a real HA, broker or blind; `hassfest`/HACS validation not run yet (item 3) |
| 3 GitHub CI and release workflows | **Written, not yet run on GitHub** | `ci.yml`, `release.yml`, Dependabot, REUSE, yamllint. Locally verified: yamllint, `reuse lint`, `actionlint`, host tests, `esphome config` for all examples, secret-free ESP8266 release build. Not yet run: pytest on py3.13, `hassfest`, HACS action, ESP32 release build, Pages deploy. Branch protection, issue/PR templates and CONTRIBUTING still to do |
| 4 Install on the board with captive portal | **Not started** | |
| 5 HA deployment and integration tests | **Not started** | |

**Soak result (5 h 24 min, ended 2026-12-07 07:01 when the board was reflashed for the fan test; the 8 h target was not reached):**
0 reboots, 0 watchdog/crash lines, free heap flat (28.4-29.6 KB, slope -2 B/h), 474 valid requests OK, 639 hostile payloads each rejected with the expected code, 6 `busy` floods handled, 21/21 RTL-SDR decode checks passed (27/27 expected requests matched, 0 unexpected bursts). Three long-loop warnings (86-146 ms) during the longest requests.

**Open findings**
1. Frame period is 2-10% longer than nominal (CC1101 `begin_tx`/`begin_rx` around every frame). The 213280 fan accepted it. Fix if another model refuses: switch TX/RX once per request.
2. Real devices need roughly the POC's +10 dBm in the owner's layout; the synthetic soak ran at -20 dBm.
3. `remote_receiver` cannot report RSSI, so `rx` messages omit it; the receive frequency defaults to the Lucci carrier, so RTS remotes are not heard unless `frequencies.rx` is changed.
4. Untested: RX, Wi-Fi/AP behaviour during long sends, OTA, captive portal.

**Next steps:** test the remaining real devices (fan buttons, uc7216t fans, one blind with a virtual remote); then item 3 (CI/release, including `hassfest` and HACS validation), items 4-5 (install and integrate).

## 0. Decisions

**Approach: an ESPHome external-component repo plus a small Home Assistant custom integration. No fork of Tasmota or ESPHome.**

| Option | ESP8266 | CC1101 TX | RTS | Licence | Verdict |
|---|---|---|---|---|---|
| ESPHome + external components | yes | built-in `cc1101` (OOK async) with `remote_transmitter` | none ready-made for ESP8266 | core C++ GPLv3, Python MIT | **chosen** |
| Tasmota | yes | no mainline CC1101 | Berry script, ESP32 only | GPLv3 | no |
| OpenMQTTGateway | yes | RCSwitch/Pilight framing only | none | GPLv3 | no |
| ESPSomfy-RTS | ESP32 only | yes | yes | Unlicense | cannot run on ESP8266 |
| Custom PlatformIO firmware | yes | yes | build it | free | **plan B** |

**State lives in Home Assistant, not on the microcontroller.** DIP switches, remote IDs, blind addresses and rolling counters are stored by the HA integration. The firmware is a stateless RF modem driven by JSON messages over MQTT ([contract](ARCHITECTURE.md#3-mqtt-contract)). Consequences: reflashing or replacing the board loses nothing; one backup (HA) covers everything; the firmware needs no flash-wear management for counters.

**Licensing: GPL-3.0-or-later for everything in this repo.** The C++ compiles into ESPHome's GPLv3 runtime, so release binaries must offer source. Rules:
- Clean-room: write protocol code from the protocol facts (timings, bit layouts), not by copying `rtl_433` (GPLv2) or other code of unclear licence.
- Do not depend on the SmartRC/ELECHOUSE driver (unclear licence); use ESPHome's built-in `cc1101`.
- Any third-party code copied in (for example MIT-licensed `somfy_cover` ideas) is recorded in `THIRD_PARTY.md` with its notice.
- Trademarks: "Somfy", "RTS", "Lucci Air" are used descriptively only, with a non-affiliation disclaimer (in the README).
- Regulatory: default low transmit power; document that 433 MHz rules vary by country.
- Never commit: Wi-Fi/MQTT credentials, real blind addresses or counters, RF captures, flash images (`.gitignore` covers these).

**Risks to retire first**
1. ESPHome's `cc1101` component is unverified on ESP8266 (no hardware report found). First spike is go/no-go.
2. ESP8266 bit-banged TX can jitter while Wi-Fi is active. Measure with an RTL-SDR.
3. Blocking TX on ESP8266: a long press (PROG, ~2.4 s) must be sent a frame at a time so Wi-Fi and the watchdog keep running.
4. Fan remotes are toggle-style and one-way, so HA state is optimistic. Use RX of the real remote to correct it.
5. MQTT credentials with captive portal: ESPHome normally compiles them in. Settable-at-runtime broker settings must be proven (spike).

## 1. Build and test the microcontroller software

Dev host with the board on USB serial. Python venv with `esphome`, `esptool`; `rtl_433` and an RTL-SDR for ground truth. Back up the board's original flash first and verify the backup.

1. **Spike (go/no-go), after approval.** Minimal ESPHome YAML: `esp8266` `d1_mini`, `spi`, `cc1101` OOK, `remote_transmitter` (GDO0), `remote_receiver` (GDO2, raw dump). Pass: compiles, reads the chip over SPI, logs raw pulses from a real remote, and transmits a pulse train the RTL-SDR sees. Also prove runtime-settable MQTT broker credentials with a captive portal. If it fails, switch to plan B (PlatformIO, RadioLib, PubSubClient; same protocols and MQTT contract).
2. **Golden vectors.** Export frames from the existing Python protocol tools into `tests/vectors/*.json` (protocol, parameters → expected bytes and pulse list). Capture reference signals with the RTL-SDR for each protocol.
3. **Protocol library** (`components/rf_bridge/` (files `common.h`, `params.*`, `protocols.*`, `lucci_*`, `somfy_rts.*`; see `PROTOCOLS.md`), pure C++, no ESPHome headers): `lucci_uc7216t`, `lucci_213280`, `somfy_rts` with `encode()` and `decode()`. Host unit tests (CMake/g++) check against the vectors, plus round-trip properties (decode(encode(x)) = x; RTS checksum and scramble).
4. **`rf_bridge` component:** MQTT handler (parse, validate with strict ranges, bounded queue of 1-4 requests, `busy` result when full), per-frame TX scheduler, RX decoder publishing `rx` messages, `info`/`status` topics, runtime `config/set`.
5. **Examples:** `examples/esp8266-d1-mini.yaml` (captive portal, OTA, no credentials in the file) and an ESP32 variant.
6. **Bench tests, in order:**
   1. TX timing: capture the board's output with the RTL-SDR and decode with the reference decoders; frames must match and timing be within ±5%.
   2. Jitter: repeat the check while Wi-Fi is loaded (ping flood plus repeated sends).
   3. Malformed and hostile MQTT payloads are rejected without crashing (fuzz a few hundred).
   4. Real devices, one at a time: each fan model (every button), then a blind (up/down/stop); pair one virtual remote.
   5. Heap and uptime soak (24 h) with periodic commands.
   6. OTA update keeps working and keeps Wi-Fi/MQTT settings.


### Spike results (2026-12-06): GO with caveats

ESPHome 2026.11.2 builds for the D1 mini with the built-in `cc1101` (OOK, async) and `remote_transmitter`/`remote_receiver`, with no `api`. RAM about 40%, flash about 42% with MQTT. The chip is found over SPI (version 0x14).

- **TX verified** with an RTL-SDR: a Lucci `uc7216t` test frame decoded exactly; frame period within 0.01% and pulse widths within 0.2% of nominal; jitter about 6 us, unchanged with Wi-Fi scanning.
- **`remote_transmitter` blocks the main loop** for the whole send (1.46 s for 60 repeats; no WDT reset). The frame-at-a-time rule stands.
- **Runtime MQTT settings work:** `template` text entities with `restore_value`, `mqtt` with `enable_on_boot: false`, applied in an `on_boot` lambda via `set_broker_address/set_username/set_password`, then `mqtt.enable`. Survives reboot and reflash.
- **Untested:** RX of a real remote, Wi-Fi station traffic under load, captive portal, a real broker connection, entering the settings through the web UI.
- `remote_receiver` shows raw pulses only at `VERY_VERBOSE`. Use filter 100us, idle 5ms, tolerance 25%.
- Files: [`spike/`](../spike/).

## 2. Build and test the Home Assistant integration (`custom_components/cc1101_rf_bridge`)

1. **Storage model:** bridge (MQTT node), devices (type, name, DIP / remote ID / address), counters (persisted with an immediate save, before publish).
2. **Config flow:** add bridge (auto-detect via `status`/`info`), add fan (enter DIP or remote ID, or **learn** from a button press via `rx`), add blind (generate random 24-bit address, counter 0, **pair** guided by the PROG procedure; or import an existing virtual remote's address and counter).
3. **Entities:** `fan` (speed percentage mapped to HI/MED/LOW or SPEED1-6; direction for models that have REVERSE), `light` (fan light), `cover` (time-based position with configurable up/down durations), `button` (PROG), diagnostic sensors (availability, firmware version, last TX result). Naming: short entity IDs without redundant words, for example `fan.living_room`, `cover.office`.
4. **Bridge client:** publish with QoS 1, correlate `tx/result` by `id`, timeout and bounded retry (same counter), serialise per bridge, mark entities unavailable on `offline`.
5. **Tests:** `pytest-homeassistant-custom-component` with a fake MQTT bridge, using the shared vectors: counter persisted before publish; counter never reused or decreased; restart mid-command; retry keeps the counter; unavailable on LWT; learn flow; storage migration. CI runs `hassfest` and HACS validation.
6. **Restore from backup:** document and test the "skip ahead counter" recovery.

## 3. Publish and build (GitHub)

1. Repo `surpdeh/esphome-cc1101-rf-bridge`, public, GPL-3.0 (created).
2. Branch protection on `main`, required checks, Dependabot for Actions. Issues and PR templates; `CONTRIBUTING.md` (how to add a remote model or capture one).
3. CI (`ci.yml`): host C++ tests, `esphome compile` matrix over `examples/` against the pinned and the latest ESPHome, `yamllint`, pytest for the integration, `hassfest`, HACS validation, licence/REUSE check.
4. Release (`release.yml`, tag `vX.Y.Z`): build firmware per example target, attach `firmware.factory.bin` and `firmware.ota.bin` with checksums and a source link; publish an ESP Web Tools install page and manifest on GitHub Pages; package the HA integration (HACS custom repository, `hacs.json`).
5. Docs: wiring diagrams (original drawings only), pairing guide, how to capture a new remote, protocol appendix.

## 4. Install a release on the microcontroller and configure Wi-Fi

1. Back up the existing flash; verify the file.
2. Download the release `firmware.factory.bin`, verify the checksum.
3. `esptool erase_flash`, then flash the factory image (USB), or use the web installer.
4. **Captive portal:** on first boot the board starts a fallback access point. Join it with a phone, choose the home SSID and enter the password; the board reboots onto the network. No credentials are in the binary.
5. Set the MQTT broker, user and password (runtime settings proven in the spike), with a dedicated broker user limited by ACL to `rfbridge/#`.
6. Reserve a DHCP address, confirm in the logs that it joined Wi-Fi and MQTT, and that `status` is `online`.
7. From then on, update over the air.

## 5. Home Assistant deployment and integration test (on the real system)

1. Back up the HA config and the Mosquitto config first.
2. Broker: add the dedicated `rfbridge` user (and an ACL); keep credentials out of the repo; check retained messages work.
3. Install the integration (HACS custom repository, or copy into `custom_components/`), restart HA, and add the bridge through the UI.
4. Add each fan: enter the DIP/remote ID from its remote or use **learn**. The code is stored in HA only.
5. Add each blind: import an existing virtual remote or create a new one and pair it with the PROG procedure.
6. Test through HA: every fan button, light, direction; blind open/close/stop and positions; HA restart; broker restart; board power cycle; a power cut mid-move; board swap (reflash a spare board: nothing to restore).
7. Dashboards and scenes, an automation that alerts if the bridge goes offline, and a HA backup after pairing.

## 6. Order of work

1. Approve and run the spike (go/no-go).
2. Protocol library and vectors, then `rf_bridge` component and the bench tests.
3. HA integration against a fake bridge, then against the real board with one fan and one blind.
4. CI, release workflow and docs.
5. Install on the real board, integrate all devices in HA, soak test.
6. Tag the first release.
