// SPDX-License-Identifier: GPL-3.0-or-later
// Lucci remote with 4 DIP switches: 12-bit frame `1 DDDD 0 BBBBBB`, T = 337 us.
#pragma once
#include "common.h"
#include "params.h"

namespace rfb {

const uint32_t kUcUnitUs = 337;
const uint32_t kUcGapUnits = 35;
const unsigned kUcBits = 12;
const unsigned kUcReleases = 3;
const uint8_t kUcDefaultRepeats = 20, kUcMinRepeats = 1, kUcMaxRepeats = 60;

bool uc_button_code(const char *name, uint8_t *code);  // HI MED LOW OFF LIGHT (case-sensitive)
const char *uc_button_name(uint8_t code);              // code 0 -> "release"; nullptr if not a known button
uint16_t uc_frame_value(uint8_t dip, uint8_t code);    // 12-bit value

// `repeats` button frames followed by 3 release frames.
struct Uc7216tEncoder {
  uint16_t value = 0, release_value = 0;
  uint8_t repeats = 0;
  uint8_t sent = 0;
  void begin(const TxParams &p);
  size_t frames_total() const { return (size_t) repeats + kUcReleases; }
  size_t frames_sent() const { return sent; }
  // Writes the next frame into out (cap >= kMaxFramePulses). Returns false when no frames remain or cap is too small
  // (frame not consumed). Check frames_sent() == frames_total() to tell the two apart.
  bool next_frame(pulse_t *out, size_t cap, size_t *n);
};

// Decodes one received frame (12 bits). On success fills proto, dip, code, name (nullptr if the code is not a button),
// nbits, unit_us.
struct Decoded;
bool uc_decode(const pulse_t *p, size_t n, Decoded *out);

}  // namespace rfb
