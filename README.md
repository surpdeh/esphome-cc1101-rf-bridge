# esphome-cc1101-rf-bridge

> **Status: early development.** The protocol library, the `rf_bridge` ESPHome component and example configurations exist and compile (ESP8266 and ESP32). On a bench board (D1 mini + CC1101) the transmit path, per-protocol retuning, request validation and the queue have been checked against an RTL-SDR and a hostile-payload run ([docs/BENCH-TESTS.md](docs/BENCH-TESTS.md)); **not yet tested**: real fans and blinds, receiving real remotes, Wi-Fi setup, a real MQTT broker, OTA. The Home Assistant integration (`custom_components/cc1101_rf_bridge`, [docs/HOME-ASSISTANT.md](docs/HOME-ASSISTANT.md)) is written and passes its tests against a fake board, but has not been run on a real Home Assistant. Setup guide: [docs/CONFIGURATION.md](docs/CONFIGURATION.md). Design: [docs/PLAN.md](docs/PLAN.md), [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

Control 433 MHz ceiling fans (Lucci-remote-compatible) and RTS-compatible blinds from
[Home Assistant](https://www.home-assistant.io/) using a cheap ESP8266 (Wemos D1 mini) or ESP32
with a CC1101 transceiver, talking over MQTT.

Design goals

- **A "dumb" RF modem on the microcontroller.** It holds no pairing codes, DIP settings or rolling
  counters. Reflashing or replacing it loses nothing.
- **Home Assistant owns the devices.** A small custom integration stores each fan's DIP/remote ID and each
  blind's address and rolling counter, and exposes normal `fan`, `light` and `cover` entities.
- **Built on ESPHome** (external components), so you get OTA updates, captive-portal Wi-Fi setup and MQTT for free.
- Open: GPL-3.0-or-later.

## Disclaimers

- This project is not affiliated with, endorsed by or sponsored by Somfy or Lucci Air. "Somfy", "RTS" and
  "Lucci Air" are trademarks of their respective owners and are used only to describe compatibility.
- Radio rules differ by country. Many places allow low-power licence-exempt use around 433 MHz; some
  (for example the US) restrict it. Keep transmit power low and check your local regulations.
- Use a *virtual* remote address for blinds. Never transmit using a real remote's address: you will desynchronise that remote.

## License

GPL-3.0-or-later. See [LICENSE](LICENSE).
