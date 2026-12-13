// SPDX-License-Identifier: GPL-3.0-or-later
#include "params.h"

#include <string.h>

#include "lucci_213280.h"
#include "lucci_uc7216t.h"
#include "protocols.h"
#include "somfy_rts.h"

namespace rfb {

const char *err_name(Err e) {
  switch (e) {
    case Err::ok: return "ok";
    case Err::bad_params: return "bad_params";
    case Err::unknown_protocol: return "unknown_protocol";
    case Err::unknown_button: return "unknown_button";
    case Err::out_of_range: return "out_of_range";
  }
  return "bad_params";
}

const char *protocol_name(Protocol p) {
  switch (p) {
    case Protocol::lucci_uc7216t: return "lucci_uc7216t";
    case Protocol::lucci_213280: return "lucci_213280";
    case Protocol::somfy_rts: return "somfy_rts";
    case Protocol::gate_opening: return "gate_opening";
    case Protocol::none: break;
  }
  return "";
}

Protocol protocol_from_name(const char *name) {
  if (!name)
    return Protocol::none;
  if (strcmp(name, "lucci_uc7216t") == 0)
    return Protocol::lucci_uc7216t;
  if (strcmp(name, "lucci_213280") == 0)
    return Protocol::lucci_213280;
  if (strcmp(name, "somfy_rts") == 0)
    return Protocol::somfy_rts;
  return Protocol::none;
}

void TxRequest::set_top(const char *k, const Value &v) {
  if (!k)
    return;
  if (strcmp(k, "id") == 0)
    id = v;
  else if (strcmp(k, "proto") == 0)
    proto = v;
  else if (strcmp(k, "params") == 0)
    params = v;
}

void TxRequest::set_param(const char *k, const Value &v) {
  if (!k) {
    unknown_field = true;
    return;
  }
  Value *slot = nullptr;
  if (strcmp(k, "dip") == 0) slot = &dip;
  else if (strcmp(k, "button") == 0) slot = &button;
  else if (strcmp(k, "remote_id") == 0) slot = &remote_id;
  else if (strcmp(k, "address") == 0) slot = &address;
  else if (strcmp(k, "counter") == 0) slot = &counter;
  else if (strcmp(k, "command") == 0) slot = &command;
  else if (strcmp(k, "repeats") == 0) slot = &repeats;
  else if (strcmp(k, "key") == 0) slot = &key;
  if (slot)
    *slot = v;
  else
    unknown_field = true;
}

static int hexval(char c) {
  if (c >= '0' && c <= '9') return c - '0';
  if (c >= 'a' && c <= 'f') return c - 'a' + 10;
  if (c >= 'A' && c <= 'F') return c - 'A' + 10;
  return -1;
}

bool parse_hex(const char *s, uint32_t *out) {
  if (!s || s[0] != '0' || (s[1] != 'x' && s[1] != 'X'))
    return false;
  uint32_t v = 0;
  unsigned digits = 0;
  for (const char *c = s + 2; *c; c++) {
    const int h = hexval(*c);
    if (h < 0 || ++digits > 8)
      return false;
    v = (v << 4) | (uint32_t) h;
  }
  if (digits == 0)
    return false;
  *out = v;
  return true;
}

bool parse_dip(const char *s, uint8_t *out) {
  if (!s || strlen(s) != 7)
    return false;
  uint8_t v = 0;
  for (int i = 0; i < 4; i++) {
    const char c = s[2 * i];
    if (c != '0' && c != '1')
      return false;
    if (i < 3 && s[2 * i + 1] != '-')
      return false;
    v = (uint8_t) ((v << 1) | (c - '0'));
  }
  *out = v;
  return true;
}

void format_dip(uint8_t dip, char out[8]) {
  for (int i = 0; i < 4; i++) {
    out[2 * i] = ((dip >> (3 - i)) & 1) ? '1' : '0';
    out[2 * i + 1] = i < 3 ? '-' : '\0';
  }
}

void format_hex(uint32_t v, unsigned digits, char *out) {
  static const char H[] = "0123456789ABCDEF";
  if (digits < 1) digits = 1;
  if (digits > 8) digits = 8;
  out[0] = '0';
  out[1] = 'x';
  for (unsigned i = 0; i < digits; i++)
    out[2 + i] = H[(v >> (4 * (digits - 1 - i))) & 0xF];
  out[2 + digits] = '\0';
}

static bool is_str(const Value &v) { return v.kind == Kind::Str && v.str != nullptr; }
static bool is_int(const Value &v) { return v.kind == Kind::Int; }
static bool present(const Value &v) { return v.kind != Kind::Missing; }

Err validate(const TxRequest &r, TxParams *out) {
  if (!r.root_is_object)
    return Err::bad_params;
  if (!is_str(r.id)) {
    return Err::bad_params;
  } else {
    size_t len = 0;
    while (len < 65 && r.id.str[len])
      len++;
    if (len < 1 || len > 64)
      return Err::bad_params;
  }
  if (!is_str(r.proto))
    return Err::bad_params;
  const Protocol proto = protocol_from_name(r.proto.str);
  if (proto == Protocol::none)
    return Err::unknown_protocol;
  if (r.params.kind != Kind::Object)
    return Err::bad_params;

  // field names and presence
  if (r.unknown_field)
    return Err::bad_params;
  const bool uc = proto == Protocol::lucci_uc7216t, t2 = proto == Protocol::lucci_213280,
             rts = proto == Protocol::somfy_rts;
  if ((present(r.dip) && !uc) || (present(r.button) && rts) || (present(r.remote_id) && !t2) ||
      (present(r.address) && !rts) || (present(r.counter) && !rts) || (present(r.command) && !rts) ||
      (present(r.key) && !rts))
    return Err::bad_params;
  if ((uc && !(present(r.dip) && present(r.button))) || (t2 && !(present(r.remote_id) && present(r.button))) ||
      (rts && !(present(r.address) && present(r.counter) && present(r.command))))
    return Err::bad_params;

  // types and formats
  TxParams p;
  p.proto = proto;
  uint32_t address = 0, remote = 0;
  if (uc) {
    if (!is_str(r.dip) || !parse_dip(r.dip.str, &p.dip))
      return Err::bad_params;
  } else if (t2) {
    if (!is_str(r.remote_id) || !parse_hex(r.remote_id.str, &remote))
      return Err::bad_params;
  } else {
    if (!is_str(r.address) || !parse_hex(r.address.str, &address))
      return Err::bad_params;
    if (!is_int(r.counter))
      return Err::bad_params;
    if (!is_str(r.command))
      return Err::bad_params;
  }
  if (!rts && !is_str(r.button))
    return Err::bad_params;
  if ((present(r.repeats) && !is_int(r.repeats)) || (present(r.key) && !is_int(r.key)))
    return Err::bad_params;

  // button / command names
  if (rts) {
    if (!rts_command_code(r.command.str, &p.code))
      return Err::unknown_button;
  } else if (uc) {
    if (!uc_button_code(r.button.str, &p.code))
      return Err::unknown_button;
  } else {
    if (!t213_button_code(r.button.str, &p.code))
      return Err::unknown_button;
  }

  // ranges
  if (t2) {
    if (remote > 0xFFFF)
      return Err::out_of_range;
    p.remote_id = (uint16_t) remote;
  }
  if (rts) {
    if (address > 0xFFFFFF)
      return Err::out_of_range;
    if (r.counter.num < 0 || r.counter.num > 0xFFFF)
      return Err::out_of_range;
    p.address = address;
    p.counter = (uint16_t) r.counter.num;
    if (present(r.key)) {
      if (r.key.num < 0 || r.key.num > 0xFF)
        return Err::out_of_range;
      p.key = (uint8_t) r.key.num;
      p.has_key = true;
    } else {
      p.key = rts_default_key(p.counter);
    }
  }
  int64_t lo, hi, def;
  if (uc) { lo = kUcMinRepeats; hi = kUcMaxRepeats; def = kUcDefaultRepeats; }
  else if (t2) { lo = kT213MinRepeats; hi = kT213MaxRepeats; def = kT213DefaultRepeats; }
  else { lo = kRtsMinRepeats; hi = kRtsMaxRepeats; def = kRtsDefaultRepeats; }
  if (present(r.repeats)) {
    if (r.repeats.num < lo || r.repeats.num > hi)
      return Err::out_of_range;
    p.repeats = (uint8_t) r.repeats.num;
  } else {
    p.repeats = (uint8_t) def;
  }
  *out = p;
  return Err::ok;
}

}  // namespace rfb
