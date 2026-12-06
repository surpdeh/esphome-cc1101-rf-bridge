// SPDX-License-Identifier: GPL-3.0-or-later
// Shared pulse-width coding of both Lucci remotes (internal helper).
#pragma once
#include "common.h"

namespace rfb {

// sync 1T high; bit 0 = 2T low + 1T high; bit 1 = 1T low + 2T high; trailing gap of gap_units*T low.
void pwm_encode_frame(PulseWriter &w, uint32_t value, unsigned nbits, uint32_t unit_us, uint32_t gap_units);

// Decodes one frame from a pulse buffer. Tolerant of timing error: the unit is estimated from the data and each
// bit is decided by comparing its low and high pulse. Accepts nbits in {12, 23, 24}. Skips leading low pulses; stops
// at the first long low (>= 3 ms) or the end of the buffer. Returns false if the buffer is not such a frame.
bool pwm_decode_frame(const pulse_t *p, size_t n, uint32_t *value, unsigned *nbits, uint32_t *unit_us);

}  // namespace rfb
