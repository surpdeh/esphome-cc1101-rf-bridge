# esphome-cc1101-rf-bridge

> **Status: design phase.** No firmware or integration code yet. See [docs/PLAN.md](docs/PLAN.md) and [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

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
