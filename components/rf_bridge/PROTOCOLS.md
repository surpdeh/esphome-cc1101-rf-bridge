# Protocol library (`rfb::`)

These files sit directly in `components/rf_bridge/` (ESPHome copies only top-level files of a component directory); the host tests build them without the ESPHome glue (`rf_bridge.cpp`, `automation.h`).


Pure C++ (builds as C++11/14/17, `-fno-exceptions -fno-rtti`), no ESPHome or Arduino headers, no heap, no
`std::string`/containers. Everything is verified against the golden vectors in [`tests/vectors/`](../../../tests/vectors/SCHEMA.md).
Timing and bit layouts are described there; this file is the API.

| File | Content |
|---|---|
| `common.h` | `pulse_t` (int32 microseconds, positive = on, negative = off), `Err`, `Protocol`, `kMaxFramePulses`, `PulseWriter` |
| `params.h/.cpp` | `Value`, `TxRequest` (flat request model), `TxParams` (validated), `validate()`, hex/DIP parse and format helpers |
| `lucci_uc7216t.*`, `lucci_213280.*`, `somfy_rts.*` | button tables, per-protocol `Encoder` and decoder |
| `lucci_pwm.*` | pulse-width coding shared by both Lucci remotes (internal) |
| `gate_opening.*` | opening detector (gate sensor), receive only: `gate_decode()` (no encoder; `protocol_from_name("gate_opening")` is `none`, so `tx/set` rejects it) |
| `protocols.h/.cpp` | umbrella: `TxSequence`, `encode_all()`, `Decoded`, `decode_any()` |

## Transmit

```cpp
rfb::TxRequest req;                       // filled by the JSON layer (see below)
rfb::TxParams params;
rfb::Err e = rfb::validate(req, &params); // Err::ok or the error code for tx/result
rfb::TxSequence seq;                      // 28 bytes, no heap
seq.begin(params);
rfb::pulse_t buf[rfb::kMaxFramePulses];   // 129 x 4 = 516 bytes
size_t n;
while (seq.next_frame(buf, sizeof buf / sizeof buf[0], &n)) {
  // transmit buf[0..n): starts high, ends with the trailing low gap; one frame per loop() iteration
}
```

`frames_total()` / `frames_sent()` / `done()` give progress. `next_frame` returns false when no frames remain, or
(without consuming a frame) when `cap < kMaxFramePulses`. Each frame is exactly `pulses[frame_bounds[i]:frame_bounds[i+1]]` of the vector.
`encode_all()` concatenates everything into a caller buffer (tests, tools).

Largest frame: the Somfy repeat frame, at most 129 pulses (14 hardware-sync + 2 software-sync + 112 half-bits + gap).
Observed maximum in the vectors and worst-case data patterns: 128. Encoder state: 6 (uc7216t), 8 (213280), 9 (Somfy) bytes;
`TxSequence` 28 bytes; 32-bit arithmetic only.

### Semantics (as fixed in SCHEMA.md)

* `lucci_uc7216t`: `repeats` (default 20, 1..60) is the number of button frames, followed by 3 fixed release frames (same DIP, button code 0).
* `lucci_213280`: `repeats` (default 15, 1..60) identical frames, no release.
* `somfy_rts`: one first frame (wake-up, 2 hw-sync) plus `repeats` repeat frames (7 hw-sync); default 2, range 0..32.
  `command` `stop` is an alias of `my` (code 1). Optional `key` (0..255) overrides the default `0xA0 | ((counter+1) & 0xF)`.
* Names are case-sensitive. Hex strings are `0x` + 1..8 hex digits (either case); DIP is exactly `d-d-d-d`.

## Request model and validation

The library has no JSON dependency. The JSON layer copies parsed values into a `TxRequest`:

```cpp
req.root_is_object = doc.is<JsonObject>();           // false for non-JSON, arrays, strings, null
req.set_top("id", Value::make_str(...));              // top-level keys id / proto / params; others are ignored
req.set_top("params", Value::make_object());          // or Value::make_other() for a non-object
req.set_param("dip", Value::make_str(...));           // each key of params; unknown keys flag bad_params
// ints: Value::make_int(int64); bool/float/null/array: Value::make_other(); strings are NOT copied (keep them alive)
```

`validate()` follows `validate_request` in `tools/gen_vectors.py`: structure (id string 1..64 chars), proto,
field names/presence, types and formats, button/command name, ranges. Errors: `bad_params`, `unknown_protocol`,
`unknown_button`, `out_of_range` (`err_name()` gives the string). `busy` is the component's, not the library's.

## Receive

`decode_any(pulses, n, &Decoded)` takes one burst of signed pulses as `remote_receiver` reports it (idle 5 ms).
It picks Somfy if a ~4.8 ms high pulse is present, else the gate sensor (strict: exactly 24 high/low pairs with 1T/3T pulses, 250-750 / 1000-1900 us), else Lucci by bit count (12 = uc7216t, 24 / 23 = 213280). The gate check goes before Lucci because its 24-bit frame would otherwise be mis-read as a 213280 one.
`uc_decode`, `t213_decode`, `rts_decode` decode a single protocol.

* Lucci: unit estimated from the data; each bit decided by comparing its low and high pulse; passes vectors with +-20% per-pulse jitter.
  213280 with the first bit lost (23 bits) returns `truncated = true`: `remote_id` is not valid, the button is.
  `name` is `nullptr` for an unknown code; uc7216t code 0 is `"release"`.
* Somfy: locates the software sync, accepts a buffer that starts at the wake-up, any hw-sync, or the software sync, with or without the trailing gap.
  Returns the frame even if the checksum fails (`checksum_ok = false`); `name` is the canonical command (`my`, never `stop`).
* `Decoded` is 32 bytes; decoders use about 150 bytes of stack at most and never allocate.

* Gate sensor: `Decoded::address` holds the 20-bit unit id, `code` the data nibble, `name` is `"opened"` for 8 and `nullptr` (dropped) otherwise. The burst may start with a gap and end with the 1T sync pulse and gap, or lack either. Repeats are collapsed by the `rx_min_interval` debounce (set it to about 2 s).

Use `format_dip()` / `format_hex()` to build the `rx` message strings.

## Tests

`tests/firmware/run.sh` builds and runs everything (plain, ASan+UBSan, C++11, C++14). Tests are generated from the vectors
by `tools/gen_test_header.py` (`--check` verifies `tests/firmware/generated/vectors_data.h` is current; also run by `ctest`).
