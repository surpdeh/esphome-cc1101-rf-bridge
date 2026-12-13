# Configuration guide

How to build, wire, provision and check an RF bridge board. **Only part of this guide has been tested on hardware**: on a bench board the
transmit path, retuning, request validation and queue were checked with an RTL-SDR and the serial log (see [BENCH-TESTS.md](BENCH-TESTS.md)); the
captive portal, Wi-Fi station mode, the web UI settings, a real MQTT broker, OTA, receiving, and real fans and blinds have not been tried. Expect to
find problems and please report them.

Contents: [1 Parts and wiring](#1-parts-and-wiring), [2 Build and flash](#2-build-and-flash), [3 First boot: Wi-Fi and MQTT](#3-first-boot-wi-fi-and-mqtt),
[4 Broker user and ACL](#4-broker-user-and-acl), [5 Check it works](#5-check-it-works), [6 Security trade-offs](#6-security-trade-offs),
[7 Alternatives](#7-alternatives), [8 Troubleshooting](#8-troubleshooting)

## 1. Parts and wiring

* Wemos D1 mini (ESP8266, CP210x USB serial; an ESP32 DevKit also works) and a CC1101 433 MHz module (for example E07-M1101D).
* **3.3 V only.** The CC1101 is not 5 V tolerant. Power it from the 3V3 pin, never from 5V, and do not use 5 V logic on its pins.
* Antenna: use the matching 433 MHz antenna (a spring or a 17.3 cm wire as a quarter-wave stub is the usual minimum). Never transmit with
  no antenna connected. Keep the antenna away from the ESP's own antenna and USB cable.
* Keep the SPI wires short (under about 10 cm). Add a 10 uF capacitor close to the module's supply pins if you see random resets.

Wemos D1 mini (`examples/esp8266-d1-mini.yaml`):

| CC1101 pin | D1 mini pin | GPIO | Function |
|---|---|---|---|
| VCC | 3V3 | | supply, 3.3 V |
| GND | G | | ground |
| SCK | D5 | 14 | SPI clock |
| SI (MOSI) | D7 | 13 | SPI data to the radio |
| SO (MISO) | D6 | 12 | SPI data from the radio |
| CSN | D8 | 15 | chip select |
| GDO0 | D1 | 5 | transmit data (async serial input of the radio) |
| GDO2 | D2 | 4 | receive data (async serial output of the radio) |

ESP32 DevKit (`examples/esp32-devkit.yaml`; standard VSPI pins plus two free GPIOs): SCK 18, SI/MOSI 23, SO/MISO 19, CSN 5, GDO0 25, GDO2 26,
VCC 3V3, GND GND. Change them in the YAML if your board differs.

## 2. Build and flash

Install [ESPHome](https://esphome.io/guides/installing_esphome) (the code is written against 2026.11.2).

```bash
git clone https://github.com/surpdeh/esphome-cc1101-rf-bridge.git
cd esphome-cc1101-rf-bridge/examples
cp secrets.example.yaml secrets.yaml      # edit: choose your own passwords (secrets.yaml is git-ignored)
esphome run esp8266-d1-mini.yaml          # first flash over USB; later runs can use OTA
```

What the example does, so you can adapt it:

| Part | Purpose |
|---|---|
| `packages/runtime_mqtt.yaml` | MQTT broker host, port, user and password are **entered in the web UI after the first boot** and stored in flash (not in the firmware). Default. |
| `packages/secrets_mqtt.yaml` | Fallback: broker settings compiled in from `secrets.yaml`. Swap the `mqtt:` line in the `packages:` section. |
| `packages/security_secrets.yaml` | Passwords for the setup access point, OTA and the web UI from `secrets.yaml`. Recommended when you build it yourself. |
| `packages/security_open.yaml` | Shared pre-built binary without secrets: open access point, no OTA password, no web login. See [section 6](#6-security-trade-offs). |
| `wifi: ap:` and `captive_portal:` | No Wi-Fi credentials in the file. The board creates an access point named `rfbridge` (the `name` substitution) and you pick your network from your phone. |
| `rf_bridge:` | Transmits on request, retunes the CC1101 per protocol (`frequencies:`; RTS 433.42 MHz, the Lucci remotes 433.98 MHz), listens for the real remotes between transmissions. |
| `output_power: -10` (`tx_power`) | Low on purpose. Radio regulations for 433 MHz differ by country; check yours before raising it. |
| sensors | Uptime, Wi-Fi signal and free heap (ESP8266) published to MQTT every 60 s. Remove the `sensor:` and `debug:` blocks to save flash. |

To use a released version of the component instead of the local copy, replace the `external_components:` source with
`github://surpdeh/esphome-cc1101-rf-bridge@vX.Y.Z` (pin a tag; the line is in the example, commented out).

## 3. First boot: Wi-Fi and MQTT

1. Power the board. With no saved Wi-Fi it starts an access point called `rfbridge` (password from `ap_password` if you used
   `security_secrets.yaml`; open with `security_open.yaml`).
2. Join it with a phone. The captive portal page opens (or browse to `http://192.168.4.1`). Choose your Wi-Fi network, enter its password and
   save. The board reboots and joins the network; the credentials are stored in flash.
3. Find its address (router DHCP list, or `rfbridge.local` if mDNS works on your network) and open `http://<address>/` in a browser. Log in with
   `web_username` / `web_password` if you used `security_secrets.yaml`.
4. In the **Config** section, enter **MQTT broker host**, **MQTT port** (default 1883), **MQTT username** and **MQTT password** (shown masked).
   Each field is applied about 3 seconds after you stop editing, and the board then connects. The **MQTT connected** sensor turns on.
5. Settings, including Wi-Fi, are kept across reboots and OTA updates. Clear the host field to switch MQTT off again. Until a host is set, MQTT stays off:
   the board does not retry any broker and does not reboot because of it.

Reserve a DHCP lease for the board in your router.

Not yet checked on hardware: the captive portal flow with an AP-only `wifi:` block, and that settings survive an OTA update.

## 4. Broker user and ACL

Give the bridge its own broker user that can only touch `rfbridge/#`. Example for Mosquitto (placeholders; choose your own names):

```bash
mosquitto_passwd -c /etc/mosquitto/passwd rfbridge-device      # asks for a password; use another user for Home Assistant
```

`/etc/mosquitto/acl`:

```
# the board
user rfbridge-device
topic readwrite rfbridge/#

# the Home Assistant integration (its own user)
user homeassistant-rf
topic readwrite rfbridge/#
```

and in `mosquitto.conf`: `password_file /etc/mosquitto/passwd`, `acl_file /etc/mosquitto/acl`, `allow_anonymous false`. Reload the broker. If you run the
Home Assistant Mosquitto add-on, create the users in its configuration instead. The topics used are listed in
[ARCHITECTURE.md](ARCHITECTURE.md#3-mqtt-contract) (`rfbridge/<node>/status`, `info`, `tx/set`, `tx/result`, `rx`, `config/set`, `config/result`, plus the diagnostic sensors).

## 5. Check it works

With `mosquitto_sub`/`mosquitto_pub` (replace the placeholders; `rfbridge` is the node name):

```bash
# watch everything from the bridge
mosquitto_sub -h <broker> -u <user> -P <password> -v -t 'rfbridge/rfbridge/#'
```

You should see `rfbridge/rfbridge/status online` (retained), then `info` (retained), for example
`{"version":"0.1.0","protocols":["lucci_uc7216t","lucci_213280","somfy_rts"],"freq_mhz":{"lucci_uc7216t":433.98,"lucci_213280":433.98,"somfy_rts":433.42},"rx_freq_mhz":433.98,"power_dbm":-10,"rx":true}`,
and diagnostic sensor values once a minute.

Send transmit requests (the ids and codes are synthetic; use your own remote's codes, and never the address of a real remote for a blind):

```bash
# Lucci fan with DIP switches: button HI (LOW, MED, HI, OFF, LIGHT)
mosquitto_pub -h <broker> -u <user> -P <password> -q 1 -t rfbridge/rfbridge/tx/set \
  -m '{"id":"t1","proto":"lucci_uc7216t","params":{"dip":"1-0-1-0","button":"HI"}}'

# Lucci fan with a 16-bit remote id
mosquitto_pub ... -t rfbridge/rfbridge/tx/set \
  -m '{"id":"t2","proto":"lucci_213280","params":{"remote_id":"0x1234","button":"SPEED3"}}'

# RTS-compatible blind with a virtual remote address; the counter must increase with every command
mosquitto_pub ... -t rfbridge/rfbridge/tx/set \
  -m '{"id":"t3","proto":"somfy_rts","params":{"address":"0x123456","counter":1,"command":"up"}}'
```

Each request is answered on `.../tx/result`, for example `{"id":"t1","ok":true,"frames":23,"ms":560}` or `{"id":"t1","ok":false,"error":"unknown_button"}`.
Press a button on a real remote: an `rx` message with the decoded code appears (only for remotes inside the receive filter around the `rx` frequency, 433.98 MHz by default; for gate sensors see "Opening detector" below).
The full list of fields and errors is in [../tests/vectors/SCHEMA.md](../tests/vectors/SCHEMA.md) and
[../components/rf_bridge/README.md](../components/rf_bridge/README.md).

Test without any network: the `rf_bridge.inject` action runs a request from a timer and logs the result (see the component README). The UART log
(`esphome logs esp8266-d1-mini.yaml`, level INFO) shows one line per request. Without Wi-Fi and MQTT this exercises the encoder, queue, frame timing
and radio retuning, but not the broker path, the web UI or RX of real remotes.

### Opening detector (gate sensor): receive setup

The detector transmits OOK near 433.77-433.91 MHz (the oscillators of two units were 136 kHz apart), not on 433.98 MHz, and its
filter must be wider than the 203 kHz used for the remotes. One receiver setting that covers both the gate sensors and the
433.98 MHz fan remotes (the bridge has a single `rx` frequency):

```yaml
cc1101:
  filter_bandwidth: 325kHz
rf_bridge:
  frequencies:
    rx: 433.90MHz
  rx_min_interval: 2s     # one opening is ~20 identical frames over ~1.3 s; report it once
```

Then open the gate: an `rx` message `{"proto":"gate_opening","params":{"id":"0xF00D1","data":8},...}` appears (the id here is a
synthetic example). Add the detector in Home Assistant using that id. **Untested on a real CC1101** at the time of writing: the
decoder is verified against RTL-SDR captures only. If the output is noisy or nothing arrives, check the RTL-SDR capture of the same opening, narrow the
bandwidth or tune `rx` to the detector's own carrier. A wider filter lowers sensitivity and raises noise for the other remotes: check
that your fan remotes are still received.

## 6. Security trade-offs

A released binary cannot contain your secrets, ESPHome fixes the access point, OTA and web passwords at build time, and only Wi-Fi and the
MQTT settings above can be entered at run time. Hence two profiles:

| | `security_secrets.yaml` (build it yourself) | `security_open.yaml` (shared binary) |
|---|---|---|
| Setup access point | WPA2 password | open, only while Wi-Fi is not connected |
| OTA | password | none |
| Web UI (MQTT settings, entities) | digest login | none |
| Wi-Fi/MQTT credentials in the binary | none | none |
| Who can reconfigure or reflash it | someone with your passwords | anyone within radio range during setup, then anyone on your LAN |

Recommendations: provision the open variant while no strangers are in range, keep the board on a trusted or IoT VLAN, and move to
a self-built image as soon as convenient (OTA from the open image to your own build works). In both profiles the stored MQTT password is masked in the
UI and web API but sits unencrypted in flash. Use a dedicated broker user limited by ACL to `rfbridge/#`. If you do not need the web UI after setup,
you can remove `web_server:` in your own build and use the compile-time mode ([section 7](#7-alternatives)).

Cost on the ESP8266 (static, from the build): `esp8266-d1-mini.yaml` uses 36.1 kB of 80 kB RAM and 489 kB of 1044 kB flash (47 %). The same file with
compile-time MQTT secrets uses 35.1 kB / 467 kB; web UI version 3 instead of 2 adds about 13 kB of flash. Runtime free heap on the bench (fallback access point only, no Wi-Fi station, no MQTT): about 29 kB free, largest block about 29 kB, stable over the soak ([BENCH-TESTS.md](BENCH-TESTS.md)); it will be lower with Wi-Fi station and MQTT connections.
The **Free heap** sensor reports it.

## 7. Alternatives

* **Compile-time MQTT secrets.** In the example change `mqtt: !include packages/runtime_mqtt.yaml` to `packages/secrets_mqtt.yaml`, fill `mqtt_broker`,
  `mqtt_username`, `mqtt_password` in `secrets.yaml`, and remove `web_server:` if you do not want it. Standard ESPHome behaviour; the credentials live in the
  firmware image (do not share the binary) and need a rebuild to change.
* **Wi-Fi compiled in.** Add `ssid: !secret wifi_ssid` and `password: !secret wifi_password` under `wifi:` (the captive portal remains as fallback).
* **Different frequencies.** Set `frequencies:` under `rf_bridge:`; the receiver only hears remotes on the `rx` frequency.

## 8. Troubleshooting

| Symptom | Check |
|---|---|
| Log shows `Failed to enter TX state` or the chip version is wrong | Wiring (MISO/MOSI swapped, CSN on the wrong pin), 3.3 V supply, a loose SPI wire. A working chip reports version 0x14 (or 0x04). |
| No access point appears | Wi-Fi credentials are already saved but the network is unreachable: wait about 90 s for the fallback AP. To start over, flash with `esptool erase_flash`. |
| Web UI shows no MQTT entities | The configuration needs `web_server:` and the `runtime_mqtt` package; the example uses web UI `version: 2` (smaller than 3); the page loads its JavaScript from the internet, so the browser needs internet access. |
| `MQTT connected` stays off | Log line `MQTT settings applied` must show your host. Wrong host/port/credentials or ACL; test with `mosquitto_sub` from another machine. An empty host keeps MQTT off by design. |
| Requests answered `busy` | The queue (4 requests) is full: HA must wait for `tx/result`. |
| Fan or blind does not react | Antenna, distance, `tx_power`; try `frequencies:` closer to your remote's measured carrier; RTS counters must never decrease; the blind must be paired to the virtual address first. |
| Random resets, heap warnings | Check **Free heap**; keep the web UI closed when idle, lower the number of sensors. |
