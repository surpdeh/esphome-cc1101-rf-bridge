// SPDX-License-Identifier: GPL-3.0-or-later
// Opening detector (gate sensor), receive only: 24 bits = 20-bit unit id + 4-bit data (0x8 = opened), OOK, T ~ 480-500 us.
// Bit 0 = 1T high + 3T low, bit 1 = 3T high + 1T low, then a 1T sync pulse and a ~31T gap. Frames carry no counter.
#pragma once
#include "common.h"

namespace rfb {

const unsigned kGateBits = 24;
const uint8_t kGateDataOpened = 0x8;

struct Decoded;

// Decodes one burst: optional leading gap, exactly 24 high/low bit pairs, then optionally the sync pulse and gap.
// Sets proto = gate_opening, address = 20-bit id, code = data nibble, name = "opened" when the data nibble is 0x8
// (nullptr otherwise, so the frame is dropped as an unknown code).
bool gate_decode(const pulse_t *p, size_t n, Decoded *out);

}  // namespace rfb
