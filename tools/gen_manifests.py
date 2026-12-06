#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Write ESP Web Tools manifests next to the factory images in <dir>: manifest-<target>.json."""
import json
import pathlib
import sys

CHIPS = {"esp8266-d1-mini": "ESP8266", "esp32-devkit": "ESP32"}


def main() -> int:
    out, version = pathlib.Path(sys.argv[1]), sys.argv[2]
    for target, chip in CHIPS.items():
        image = f"{target}.factory.bin"
        if not (out / image).is_file():
            continue
        manifest = {
            "name": "CC1101 RF Bridge",
            "version": version,
            "new_install_prompt_erase": True,
            "builds": [{"chipFamily": chip, "parts": [{"path": image, "offset": 0}]}],
        }
        (out / f"manifest-{target}.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
