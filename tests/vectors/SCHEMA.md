# Vector format (schema_version 1)

Files: `lucci_uc7216t.json`, `lucci_213280.json`, `somfy_rts.json` (valid vectors), `invalid.json` (requests to reject).
Every file is JSON with one vector per line. All values are synthetic.

## Valid vector files

```jsonc
{"schema_version": 1, "protocol": "lucci_uc7216t", "constants": {...}, "vectors": [ {...}, ... ]}
```

`constants` repeats the timing constants used (see below) so a test can sanity-check its own.

Each vector:

| Field | Meaning |
|---|---|
| `id` | unique, stable within the file |
| `protocol` | `lucci_uc7216t`, `lucci_213280` or `somfy_rts` |
| `params` | exactly the `params` object of the MQTT `tx/set` request ([ARCHITECTURE.md](../../docs/ARCHITECTURE.md) section 3). `repeats` is inside `params` when given; when omitted the protocol default applies |
| `note` | optional text |
| `repeats` | effective repeat count after defaults (meaning per protocol below) |
| `releases` | number of release frames after the button frames (3 for uc7216t, else 0) |
| `frame_bits` | bits in the logical frame: 12, 24, 56 |
| `frame_bytes` | the logical frame, upper-case hex (see below) |
| `release_frame_bytes` | uc7216t only: the release frame (button code 0) |
| `plain_bytes` | somfy only: the 7 bytes before scrambling |
| `frame_bounds` | `[0, e1, e2, ..., N]`: frame `i` is `pulses[bounds[i]:bounds[i+1]]`. Length = frames + 1 |
| `total_us` | sum of absolute pulse durations |
| `pulses` | whole transmission as signed integers in microseconds: positive = carrier on (high), negative = off (low). Exactly what ESPHome `remote_transmitter.transmit_raw` takes. Starts positive |

Every frame starts with a positive pulse and ends with a negative pulse (its trailing gap), so frames can be sent one at a
time and concatenated without merging across boundaries. Adjacent equal levels inside a frame are merged into one pulse
(for example the 640 us low after the Somfy software sync merges with the first low half-bit; a Manchester `0` then `1`
bit gives one 1280 us pulse). Lucci frames have no such merges. A frame-at-a-time encoder must produce
`pulses[bounds[i]:bounds[i+1]]` for each frame.

Timing is nominal. The proof-of-concept sender subtracts 5 us per unit (Lucci) and quantises Somfy to 157 us; those are
hardware compensation and are not part of the vectors.

### `lucci_uc7216t` (12 bits, T = 337 us)

Frame (MSB first): `1 D1 D2 D3 D4 0 B5..B0`. `D1..D4` are the DIP switches left to right as printed (ON = 1);
`params.dip` is `"d1-d2-d3-d4"` (strict: four `0`/`1` separated by `-`). `B5..B0` is a one-hot button:
`HI` 0x20, `MED` 0x10, `LOW` 0x08, `OFF` 0x02, `LIGHT` 0x01; release = 0.
`frame_bytes` is the 12-bit value right-aligned in 2 bytes, big endian (`HI` on 1-1-1-1 is `0FA0`).

Pulses of one frame: sync = 1T high; then per bit: `0` = 2T low + 1T high, `1` = 1T low + 2T high; then a trailing gap
35T low. 26 pulses, 72T = 24.26 ms.

Transmission = `repeats` button frames followed by 3 release frames (same DIP, button code 0).
Default `repeats` 20. Range 1..60.

### `lucci_213280` (24 bits, T = 350 us)

Frame: 16-bit remote id (big endian) then 8-bit button code. `params.remote_id` is a hex string. Codes: `POWER` 0xDF,
`LIGHT` 0x9F, `REVERSE` 0x2F, `SPEED1` 0x3F, `SPEED2` 0x67, `SPEED3` 0xBF, `SPEED4` 0xAF, `SPEED5` 0x6B, `SPEED6` 0x7F.
`frame_bytes` = 3 bytes (`0xFFFF` + `POWER` = `FFFFDF`). Same bit/sync encoding as uc7216t, trailing gap 30T low
(10.5 ms); 50 pulses, 103T = 36.05 ms. Transmission = `repeats` identical frames, no release frames.
Default `repeats` 15. Range 1..60.

### `somfy_rts` (56 bits, half-bit 640 us)

`params`: `address` (hex string, 24 bit), `counter` (integer, 16 bit), `command`, optional `repeats`, optional
`key` (integer 0..255).
Commands: `my` 1, `stop` 1 (alias of `my`), `up` 2, `my+up` 3, `down` 4, `my+down` 5, `up+down` 6, `prog` 8,
`sun+flag` 9, `flag` 10.

Plain bytes: `key`, `(command << 4) | checksum`, `counter hi`, `counter lo`, `address lo`, `address mid`, `address hi`.
Default key `0xA0 | ((counter + 1) & 0xF)`. Checksum: the 4-bit value that makes the XOR of all 14 nibbles of the 7 plain
bytes zero (computed with the checksum nibble 0, key included). Scramble: `tx[0] = plain[0]`, `tx[i] = plain[i] ^ tx[i-1]`
(uses the already-scrambled previous byte), i = 1..6. `frame_bytes` = the 7 scrambled bytes.

One frame, as (level, us):

* first frame only: wakeup 10200 high, 17200 low
* hardware sync: 2500 high, 2500 low, repeated 2 times in the first frame and 7 times in repeat frames
* software sync: 4800 high, 640 low
* 56 bits, MSB first, Manchester: `1` = 640 low then 640 high, `0` = 640 high then 640 low
* trailing gap 27500 low

Adjacent equal levels are merged (see above). Transmission = 1 first frame + `repeats` repeat frames
(so `repeats` 0 sends only the first frame; default 2; prog uses 16 by convention). Range 0..32. The `repeats` field of the
vector is the number of repeat frames; `frame_bounds` has `repeats + 2` entries.

### Pulse-list size rule

All vectors carry full pulses. To keep the files small the bulk vectors use `repeats` 1 or 2; a few vectors use the defaults
or the maximum (`*-default`, `-r60`, `-r32`) to exercise long sequences. Total size is about 0.6 MB.

## `invalid.json`

```jsonc
{"schema_version": 1, "error_codes": ["bad_params","unknown_protocol","unknown_button","out_of_range"],
 "cases": [{"id":"inv-000","note":"...","expect_error":"bad_params","request":{...}}, ...]}
```

`request` is the whole `tx/set` payload (already decoded); a case with `raw` instead holds a payload string that is sent
as is (not valid JSON or not an object). The firmware must answer `tx/result` with `ok:false` and `error` equal to
`expect_error`, and must not transmit.

| Code | Meaning |
|---|---|
| `bad_params` | structure, field names, types or formats are wrong: payload not a JSON object, bad `id` (string, 1..64 characters), `proto` not a string, `params` not an object, missing or unknown (extra) field, wrong JSON type (including booleans and floats where an integer is required), bad DIP string, hex string malformed (must match `0x` plus 1..8 hex digits, either case) |
| `unknown_protocol` | `proto` is a string but not one of the three names (case-sensitive) |
| `unknown_button` | `button` (Lucci) or `command` (Somfy) is a string not in the protocol's table (case-sensitive; `stop` is valid, `release` is not a user button) |
| `out_of_range` | well-formed but outside the range: `remote_id` > 0xFFFF, `address` > 0xFFFFFF, `counter` outside 0..65535, `key` outside 0..255, `repeats` outside the range of the protocol |

Order of checks (matters only when several things are wrong): structure, `proto`, field names and presence, types and formats,
button/command name, ranges. The reference implementation is `validate_request` in `tools/gen_vectors.py`.
Valid requests may use lower-case or short hex (`0xabcdef`, `0x1`) and are equivalent to the padded upper-case form.
