// SPDX-License-Identifier: GPL-3.0-or-later
// Non-allocating request model + validation. A JSON layer fills TxRequest; validate() applies the rules of
// tests/vectors/SCHEMA.md (reference: validate_request in tools/gen_vectors.py).
#pragma once
#include "common.h"

namespace rfb {

enum class Kind : uint8_t { Missing = 0, Str, Int, Object, Other };  // Other = bool, float, null, array, ...

// One parsed JSON value. `str` is NOT copied: it must stay valid and NUL-terminated until validate() returns.
struct Value {
  Kind kind = Kind::Missing;
  const char *str = nullptr;
  int64_t num = 0;
  static Value make_str(const char *s) {
    Value v;
    v.kind = s ? Kind::Str : Kind::Other;
    v.str = s;
    return v;
  }
  static Value make_int(int64_t n) {
    Value v;
    v.kind = Kind::Int;
    v.num = n;
    return v;
  }
  static Value make_object() {
    Value v;
    v.kind = Kind::Object;
    return v;
  }
  static Value make_other() {
    Value v;
    v.kind = Kind::Other;
    return v;
  }
};

// Flat model of a tx/set request. Usage from a JSON parser:
//   TxRequest r; r.root_is_object = doc.is<JsonObject>();
//   for each top-level key: r.set_top(key, value);   // id, proto, params (as Value::make_object() or other)
//   for each key of "params": r.set_param(key, value);
// A repeated key overwrites the earlier one (like most JSON parsers). Unknown top-level keys are ignored; unknown
// params keys make validate() fail with bad_params.
struct TxRequest {
  bool root_is_object = false;
  Value id, proto, params;
  // params fields (all protocols; validate() checks which are allowed for the protocol)
  Value dip, button, remote_id, address, counter, command, repeats, key;
  bool unknown_field = false;

  void set_top(const char *key, const Value &v);
  void set_param(const char *key, const Value &v);
};

// Validated, normalised parameters (all ranges checked, defaults applied).
struct TxParams {
  Protocol proto = Protocol::none;
  uint8_t dip = 0;       // uc7216t: d1<<3 | d2<<2 | d3<<1 | d4 (as printed, ON = 1)
  uint8_t code = 0;      // uc7216t: one-hot button bits; 213280: button code; somfy: 4-bit command
  uint8_t repeats = 0;   // effective, see README (uc: button frames; somfy: repeat frames after the first)
  uint8_t key = 0;       // somfy: key byte (explicit or default)
  bool has_key = false;  // somfy: key was given explicitly
  uint16_t remote_id = 0;
  uint16_t counter = 0;
  uint32_t address = 0;  // somfy, 24 bit
};

// Validates the request. Check order (matters only when several things are wrong): structure, proto, field names
// and presence, types and formats, button/command name, ranges. On Err::ok, *out is filled; otherwise untouched.
Err validate(const TxRequest &req, TxParams *out);

// Parsing/formatting helpers (also useful for rx messages).
bool parse_hex(const char *s, uint32_t *out);  // "0x" + 1..8 hex digits, either case
bool parse_dip(const char *s, uint8_t *out);   // "d-d-d-d"
void format_dip(uint8_t dip, char out[8]);     // "1-0-1-1" + NUL
void format_hex(uint32_t v, unsigned digits, char *out);  // "0x" + upper-case digits (digits 1..8) + NUL; out >= 11

}  // namespace rfb
