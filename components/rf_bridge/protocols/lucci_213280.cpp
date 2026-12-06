// SPDX-License-Identifier: GPL-3.0-or-later
#include "lucci_213280.h"

#include <string.h>

#include "lucci_pwm.h"
#include "protocols.h"

namespace rfb {

static const NameCode kButtons[] = {{"POWER", 0xDF},  {"LIGHT", 0x9F},  {"REVERSE", 0x2F},
                                    {"SPEED1", 0x3F}, {"SPEED2", 0x67}, {"SPEED3", 0xBF},
                                    {"SPEED4", 0xAF}, {"SPEED5", 0x6B}, {"SPEED6", 0x7F}};

bool t213_button_code(const char *name, uint8_t *code) {
  if (!name)
    return false;
  for (size_t i = 0; i < sizeof(kButtons) / sizeof(kButtons[0]); i++)
    if (strcmp(name, kButtons[i].name) == 0) {
      *code = kButtons[i].code;
      return true;
    }
  return false;
}

const char *t213_button_name(uint8_t code) {
  for (size_t i = 0; i < sizeof(kButtons) / sizeof(kButtons[0]); i++)
    if (kButtons[i].code == code)
      return kButtons[i].name;
  return nullptr;
}

void T213Encoder::begin(const TxParams &p) {
  value = ((uint32_t) p.remote_id << 8) | p.code;
  repeats = p.repeats;
  sent = 0;
}

bool T213Encoder::next_frame(pulse_t *out, size_t cap, size_t *n) {
  *n = 0;
  if (sent >= frames_total() || cap < kMaxFramePulses)
    return false;
  PulseWriter w(out, cap);
  pwm_encode_frame(w, value, kT213Bits, kT213UnitUs, kT213GapUnits);
  *n = w.size();
  sent++;
  return true;
}

bool t213_decode(const pulse_t *p, size_t n, Decoded *out) {
  uint32_t v, t;
  unsigned nbits;
  if (!pwm_decode_frame(p, n, &v, &nbits, &t) || nbits == 12)
    return false;
  Decoded d;
  d.proto = Protocol::lucci_213280;
  d.truncated = nbits != kT213Bits;
  d.code = (uint8_t) (v & 0xFF);
  d.remote_id = d.truncated ? 0 : (uint16_t) (v >> 8);
  d.name = t213_button_name(d.code);
  d.nbits = (uint8_t) nbits;
  d.unit_us = (uint16_t) t;
  *out = d;
  return true;
}

}  // namespace rfb
