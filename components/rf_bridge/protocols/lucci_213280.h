// SPDX-License-Identifier: GPL-3.0-or-later
// Lucci 213280 remote: 24-bit frame = 16-bit remote id + 8-bit button code, T = 350 us, no release frames.
#pragma once
#include "common.h"
#include "params.h"

namespace rfb {

const uint32_t kT213UnitUs = 350;
const uint32_t kT213GapUnits = 30;
const unsigned kT213Bits = 24;
const uint8_t kT213DefaultRepeats = 15, kT213MinRepeats = 1, kT213MaxRepeats = 60;

bool t213_button_code(const char *name, uint8_t *code);  // POWER LIGHT REVERSE SPEED1..SPEED6
const char *t213_button_name(uint8_t code);              // nullptr if unknown

struct T213Encoder {
  uint32_t value = 0;  // 24 bits
  uint8_t repeats = 0;
  uint8_t sent = 0;
  void begin(const TxParams &p);
  size_t frames_total() const { return repeats; }
  size_t frames_sent() const { return sent; }
  bool next_frame(pulse_t *out, size_t cap, size_t *n);
};

// Decodes 24 bits, or 23 bits (first bit lost: Decoded::truncated = true, remote_id is not valid, button is).
struct Decoded;
bool t213_decode(const pulse_t *p, size_t n, Decoded *out);

}  // namespace rfb
