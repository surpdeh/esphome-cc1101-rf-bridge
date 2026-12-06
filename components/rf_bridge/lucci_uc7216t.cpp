// SPDX-License-Identifier: GPL-3.0-or-later
#include "lucci_uc7216t.h"

#include <string.h>

#include "lucci_pwm.h"
#include "protocols.h"

namespace rfb {

static const NameCode kButtons[] = {{"HI", 0x20}, {"MED", 0x10}, {"LOW", 0x08}, {"OFF", 0x02}, {"LIGHT", 0x01}};

bool uc_button_code(const char *name, uint8_t *code) {
  if (!name)
    return false;
  for (size_t i = 0; i < sizeof(kButtons) / sizeof(kButtons[0]); i++)
    if (strcmp(name, kButtons[i].name) == 0) {
      *code = kButtons[i].code;
      return true;
    }
  return false;
}

const char *uc_button_name(uint8_t code) {
  if (code == 0)
    return "release";
  for (size_t i = 0; i < sizeof(kButtons) / sizeof(kButtons[0]); i++)
    if (kButtons[i].code == code)
      return kButtons[i].name;
  return nullptr;
}

uint16_t uc_frame_value(uint8_t dip, uint8_t code) {
  return (uint16_t) ((1u << 11) | ((uint32_t) (dip & 0xF) << 7) | (code & 0x3F));
}

void Uc7216tEncoder::begin(const TxParams &p) {
  value = uc_frame_value(p.dip, p.code);
  release_value = uc_frame_value(p.dip, 0);
  repeats = p.repeats;
  sent = 0;
}

bool Uc7216tEncoder::next_frame(pulse_t *out, size_t cap, size_t *n) {
  *n = 0;
  if (sent >= frames_total() || cap < kMaxFramePulses)
    return false;
  PulseWriter w(out, cap);
  pwm_encode_frame(w, sent < repeats ? value : release_value, kUcBits, kUcUnitUs, kUcGapUnits);
  *n = w.size();
  sent++;
  return true;
}

bool uc_decode(const pulse_t *p, size_t n, Decoded *out) {
  uint32_t v, t;
  unsigned nbits;
  if (!pwm_decode_frame(p, n, &v, &nbits, &t) || nbits != kUcBits)
    return false;
  if (!((v >> 11) & 1) || ((v >> 6) & 1))  // fixed bits: 1 DDDD 0 ......
    return false;
  Decoded d;
  d.proto = Protocol::lucci_uc7216t;
  d.dip = (uint8_t) ((v >> 7) & 0xF);
  d.code = (uint8_t) (v & 0x3F);
  d.name = uc_button_name(d.code);
  d.nbits = (uint8_t) nbits;
  d.unit_us = (uint16_t) t;
  *out = d;
  return true;
}

}  // namespace rfb
