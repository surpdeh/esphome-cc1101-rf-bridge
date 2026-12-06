# Bench tests

What was run on real hardware (an ESP8266 D1 mini with a CC1101, an RTL-SDR as the independent observer), what passed, what did not
get tested, and what a person with real fans, blinds and a broker should do next. Everything here uses **synthetic** codes at -20 dBm: Lucci
uc7216t DIP `1-1-1-1` / `1-0-1-0`, 213280 remote ids `0xFFFF` / `0xF00D`, RTS addresses `0xABCDEF` / `0xA1B2C3`. No real device was addressed.

The tools are in [`tools/bench/`](../tools/bench/README.md) (re-run instructions there). The firmware under test is
[`examples/bench-selftest.yaml`](../examples/bench-selftest.yaml): the normal example configuration plus a self-test package that injects
requests through `rf_bridge.inject` (the same `handle_message()` the MQTT callbacks use) on a schedule, and logs a status line every minute.
Each hostile payload is expected to give a specific error code (the table is generated from `tests/vectors/invalid.json` plus extra abuse cases).

## Results

Board: ESPHome 2026.11.2, ESP8266, no Wi-Fi station and no MQTT (fallback access point only; results were only logged). Test ran about 1 h
(about 3100 s of uninterrupted uptime in the longest run) with the SDR watching in 8 minute captures.

| # | Test | Result | Numbers |
|---|------|--------|---------|
| a | TX correctness per protocol (every request content-decoded off the air) | **PASS** | 3 captures of 480 s checked: 162 of 162 requests matched; 100 % of bursts fully correct (uc7216t 12+ frames, 213280 24-frame groups, RTS preamble, address, counter, checksum); the board's own frame count equals the encoder's; no unexpected bursts |
| a | Retune RTS -> Lucci -> RTS | **PASS** | every alternation decoded (13 RTS->Lucci and 13 Lucci->RTS per capture); carrier separation 559.76 kHz (planned 560); carrier offset about -17.5 kHz for both (crystal error), std 0.01 kHz |
| b | Pulse timing against golden vectors (+/-5 %) | **PASS** for all pulse widths, bit cells and unit times; **FAIL** for the Lucci frame period (see below) | unit T uc7216t 337.0 us (0.00 %), 213280 350.0 us (0.00 %); widths 1T/2T/sync within 0.35 %, std 3-13 us (measurement resolution 3.9 us); RTS half-bit 640 us +/-0.1 %, hw sync 2500 us (0.0 %), sw sync 4800 us (0.0 %); **frame period**: uc7216t 26.60 ms vs 24.26 ms (+9.7 %), 213280 38.53 ms vs 36.05 ms (+6.9 %), RTS 142.8 ms vs 139.6 ms (+2.3 %) |
| c | Hostile payloads | **PASS** | 1536 hostile injections of 259 distinct cases (262 in the table): all 1482 with a specified code got exactly that code; 54 "any rejection" cases (BOM, NUL, comments, duplicate keys) were rejected or ignored without effect; no reboot, no reset other than the deliberate ones from flashing; valid requests interleaved with them (271) all decoded; one real bug found and fixed (log injection, below) |
| c | Heap | **PASS** | free heap 27968 B minimum (after the 4 kB oversize payloads), 29608 B at the end, largest block 29176 B constant, fitted trend -14 B/h (noise: it is one 8 B step); no growth over 3000 s with 1500+ hostile cases |
| d | `busy` flood | **PASS** | 15 floods of 12 requests issued within one loop pass: exactly 4 accepted and 8 `busy` each time (queue limit 4), ids in order, every id answered once, no lost or duplicated results; the 4 accepted ones went on the air (checked with the SDR); the flood of 12 invalid requests gave 12 rejections and queued nothing |
| e | Frame-at-a-time yielding | **PASS** with a note | longest requests (Lucci repeats 60 = 60 frames 2.3 s; uc7216t repeats 63 frames 1.7 s; RTS repeats 32 about 4.7 s): 3 "took a long time" warnings in 52 minutes (86, 136, 146 ms; one in `rf_bridge`, two in the self-test interval), largest observed gap between 1 s ticks 141 ms, **no watchdog reset, no exception, no reboot**. A frame takes at most about 142 ms (RTS) so loops return to ESPHome between frames as designed |
| e | Access point stays alive during a long request | **UNTESTED** | the bench host cannot scan Wi-Fi, so beacons were not observed; the self-test logs `sta=` (stations) and `stall=` (largest loop gap, 141 ms); owner checklist item 1 |
| f | RX | **UNTESTED** | nothing to receive from; see the checklist |

### Findings

1. **Frame period is longer than nominal** (b). Pulse widths inside a frame are exact (the encoder's run lengths are played unchanged), but
   the frames come 2.3-2.9 ms apart further than designed because `cc1101.begin_tx` / `begin_rx` and a loop pass run around every
   frame (per-frame radio switching, see `components/rf_bridge/README.md`): uc7216t gap 11.8 -> 14.2 ms, 213280 +2.5 ms, RTS +3.2 ms (+2 %). Whether real fans accept
   this is unknown (owner checklist 5); It was not "fixed" by changing the golden vectors. If a fan refuses it, the remedy is to send a frame
   train with the radio kept in TX (a component change) not to retune the timing tables.
2. **Log injection through ids** (c) - **fixed**. A request id with control characters (`\r`, ESC, NUL...) was copied verbatim into the log line,
   so a malicious MQTT publisher could forge log lines (and terminal escapes). `rfb::log_safe()` (bridge_core.cpp) now replaces every byte outside
   0x20..0x7E with `?` when the id is logged; a host regression test is in `tests/firmware/test_core.cpp`. The id published back in `tx/result` is
   unchanged (it is JSON-escaped there).
3. **Harness artifact, not a bug**: a 4 kB heap step in the first version of the self-test was the self-test's own `std::string` keeping its capacity; fixed in the harness.
4. One `cc1101: PLL lock failed, retrying calibration` warning in the whole session (it retried and the transmission was correct). Seen after a
   flash and reset; not reproduced. Worth watching in the soak.
5. ESPHome safe mode counted "Last reset too quick" because the board was reset many times while testing; no effect on a normal run.
6. Serial lines were corrupted a few times (6 `INJ` lines in 1500 while the SDR was streaming over USB); a harness recovery handles this and no
   firmware line is affected (the firmware side counts its own mismatches: `mism=0`).

## Soak

A detached monitor keeps running on the bench host after these tests (see `tools/bench/README.md`, "Soak"): the self-test firmware with
one valid request every 45 s and one hostile case every 30 s (a short burst at -20 dBm, well below 1 % duty), a size-limited rotating
serial log (5 x 5 MB + events), and an RTL-SDR check of 60 s every 15 minutes that appends one CSV line (requests expected / matched / unexpected, carrier
offsets, period errors) and deletes its capture. `soak/report.sh` summarises uptime, boots and reset reasons, heap trend, results by code,
the decode pass rate and the last warnings. Run the report for the live numbers.

## What was NOT tested (and is therefore not claimed)

| Not tested | Why / what to expect |
|---|---|
| **Receiving** (`rx` messages from a real Lucci or RTS remote) | The CC1101 cannot hear its own transmissions (the component mutes RX during and 300 ms after TX), and no real remote was pressed. **UNTESTED.** Decoders are only tested on the host with the golden vectors. |
| Real fans and blinds | Only synthetic codes were transmitted, by design. Whether a real fan accepts frames whose period is 2.4 ms longer than a genuine remote's (see the timing section) is open. |
| Wi-Fi: captive portal, station mode, web UI, mDNS | The board only ran its fallback access point; no credentials were available. The bench host's own Wi-Fi adapter cannot scan, so the access point's beacons were not observed either (**the access point staying alive during long transmissions is therefore UNTESTED**; the loop-stall figure below is the only indirect evidence). |
| MQTT: a real broker, `tx/set` / `tx/result` over the network, retained `info`, last will | The component's handler was driven through `rf_bridge.inject`, which is the same `handle_message()` the MQTT callbacks call, but the MQTT client and the subscribe/publish glue were not exercised (results were logged only: "tx/result not published (MQTT down?)"). |
| Runtime MQTT settings through the web UI (`runtime_mqtt.yaml`) | Not entered (the stored placeholder values from the spike were restored at boot, as they are meant to be, but never used: Wi-Fi was down). |
| OTA update, settings kept across OTA | USB flashing only. |
| ESP32 target | Compiles only. |
| Runtime `config/set freq_mhz` for a valid value in the rotation | It applies to every protocol until reboot, so it is tested once, separately (see results), not in the rotation. |
| Behaviour with Wi-Fi station traffic (the spike's jitter test was done with scanning only) | The board had no network. Jitter with a loaded station link remains to be measured. |

## Manual checklist for the hands-on session

Do these in order. Stop the soak first (`tools/bench/soak.sh stop`, see below) and note that the board still runs the **self-test firmware** (it transmits by itself); flash the real configuration (`examples/esp8266-d1-mini.yaml`, built with your own `secrets.yaml`) before anything else.

0. **Flash the real firmware.** `cd examples && cp secrets.example.yaml secrets.yaml` (edit: your own passwords), then `esphome run esp8266-d1-mini.yaml --device /dev/ttyUSB0`. The flash still holds the spike's and the self-test's saved placeholder values (MQTT host `broker.invalid`, a boot counter); for a clean start run `esptool erase_flash` first (a backup of the original board image exists on the bench host). Expect on the serial log: `rf_bridge` set-up lines, `ESPHome version 2026.11.2`, no resets.
1. **Captive portal.** Power the board with no saved Wi-Fi: an access point named `rfbridge` (WPA2 with `ap_password` if you used `security_secrets.yaml`) must appear within about a minute. Join it with a phone, the portal page must open (or browse to `http://192.168.4.1`), pick your network, enter the password, save. The board must reboot, join, and keep the settings after a power cycle. Check on the serial log that nothing resets during the join. **Also while joined to the access point, ask for a long transmission** (step 3 with `repeats` 60 or an RTS `repeats` 32) and watch that the phone stays connected and the page still loads: the access point staying up during a long request is not yet verified.
2. **MQTT settings in the web UI.** Open `http://<board address>/`, log in (`web_username` / `web_password`), enter *MQTT broker host*, *port*, *username*, *password* under Config. About 3 s after the last edit the log must show `MQTT settings applied: host '...'` and the *MQTT connected* sensor must turn on. Reboot and OTA must keep them (step 7). Clearing the host must switch MQTT off without a reboot.
3. **Broker round trip** (replace the placeholders; the ids and codes below are synthetic, the node name is `rfbridge`):
   ```bash
   mosquitto_sub -h <broker> -u <user> -P <pass> -v -t 'rfbridge/rfbridge/#' &
   # expect: status online (retained), info {...} with freq_mhz, power_dbm, rx
   mosquitto_pub -h <broker> -u <user> -P <pass> -q 1 -t rfbridge/rfbridge/tx/set \
     -m '{"id":"m1","proto":"lucci_uc7216t","params":{"dip":"1-0-1-0","button":"OFF","repeats":3}}'   # -> {"id":"m1","ok":true,"frames":6,"ms":...}
   mosquitto_pub ... -m '{"id":"m2","proto":"lucci_213280","params":{"remote_id":"0xF00D","button":"POWER","repeats":3}}'   # frames 3
   mosquitto_pub ... -m '{"id":"m3","proto":"somfy_rts","params":{"address":"0xABCDEF","counter":1,"command":"my"}}'   # frames 3
   mosquitto_pub ... -m '{"id":"m4","proto":"nope","params":{}}'                                                           # -> ok:false, unknown_protocol
   mosquitto_pub ... -t rfbridge/rfbridge/config/set -m '{"id":"c1","power_dbm":-20}'                                         # -> config/result ok, then info republished
   ```
   Then stop the broker (or the Wi-Fi) and check that the board reconnects by itself, that `status` returns to `online`, and that killing the board's power makes the broker publish the last will `offline`. Send a few requests while the previous one is still transmitting and confirm `busy` appears only after four are queued.
4. **RX with a real remote.** Press a button of your Lucci remote near the board: an `rx` message `{"proto":"lucci_uc7216t","params":{"dip":...,"button":...},"ts_ms":...}` must appear on `rfbridge/rfbridge/rx` (one message per press even if held: `rx_min_interval`). The receiver listens on `rx` = 433.98 MHz by default, which hears the Lucci remotes but **not an RTS remote** (433.42 MHz). To test RTS reception set `frequencies: rx: 433.42MHz` in the YAML and reflash; do not use `config/set freq_mhz` for that, because it moves the transmit carrier of *every* protocol too (a bench override that lasts until reboot). Check that a held button gives one message and that after a transmission the receiver is back (press again).
5. **Real fan, learn the DIP.** Read the DIP code from your remote's learn step (`rx` message), then send each button (`HI MED LOW OFF LIGHT` or `POWER LIGHT REVERSE SPEED1..6`) with the default repeats and watch whether the fan reacts the first time, every time. Try `repeats` 1 and 60. If a fan ignores the bridge but obeys its remote, the +2.4 ms frame spacing (section "Timing") is the first suspect; tell us the model. Try a lower and a higher `tx_power` (within your local rules).
6. **Real blind, PROG pairing with a virtual remote.** Pick a **new** address (not the address of any real remote) and counter 0. Put the blind into programming mode with a real remote as the manufacturer describes, then send `{"id":"p1","proto":"somfy_rts","params":{"address":"0x<new>","counter":1,"command":"prog"}}`: the blind must jog. Then `up`, `my`, `down` with counters 2, 3, 4, ... (the counter must grow with every command; never reuse one). Check that a repeated counter is ignored and that a counter a few steps ahead is accepted.
7. **OTA keeps the settings.** `esphome run esp8266-d1-mini.yaml` over the network (or the web UI upload with `security_open.yaml`). After the update: Wi-Fi joins without the portal, MQTT settings are still applied (log line), no extra reboot loop, `info` republished.
8. **Power cycle and recovery.** Pull the power during a long request (`repeats` 60): the board must come back, publish `online`, and accept requests; the interrupted request is simply lost (no result), as designed. Do it a few times; the soak's reboot count and reset reason lines are the reference.
9. **Soak.** Let the final firmware run for a day with your normal automations, watch the **Free heap** and **Largest free heap block** sensors for a downward trend (the self-test soak on the bench stayed flat, without Wi-Fi station or MQTT).

### Stopping the soak and restoring the bench board

```bash
# on the bench host
SOAK_DIR=~/src/rf-bridge-work/soak ~/src/rf-bridge-work/soak/stop.sh        # logger and verifier; logs and CSV stay
~/src/rf-bridge-work/soak/report.sh                                          # final summary first, if you want it
```
The board keeps running the self-test firmware (and keeps transmitting at -20 dBm about every 45 s) until it is reflashed or unplugged.

## First real-device test (2026-12-07)

| Device | Request | Power | Result |
|---|---|---|---|
| Lucci 213280-style fan, remote on the bench | `lucci_213280` button `SPEED3`, 15 frames, 433.98 MHz | -10 dBm | **No response** (6 sends) |
| same fan, same position | same request | +10 dBm (the POC's `setpa 10`) | **Fan started** |

Takeaways:
- The low default power used for synthetic soak traffic (-20 dBm) is too low for a real fan at normal distance. Real-device use needs roughly the POC's +10 dBm in that position. Check your local limits (the CC1101 setting is the output of the module, not the radiated power) and use the lowest level that works.
- The fan accepted frames whose period is about 7% longer than nominal (see the timing table above), so the per-frame `begin_tx`/`begin_rx` overhead did not prevent operation for this model. Other models and RTS blinds are still untested.
- Still untested on real devices: uc7216t fans, RTS blinds (needs a virtual-remote PROG pairing), RX of real remotes.
