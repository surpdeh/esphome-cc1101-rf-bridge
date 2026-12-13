// SPDX-License-Identifier: GPL-3.0-or-later
#include "gate_opening.h"

#include "protocols.h"

namespace rfb {

// Measured T is 479-497 us. Accept generous bands: a short pulse is 1T, a long one 3T; the Lucci remotes (T = 337/350
// us, 2T = 700 us) never have a high/low pair with a pulse >= kLongMin, so they cannot be mistaken for this protocol.
static const uint32_t kShortMin = 250, kShortMax = 750, kLongMin = 1000, kLongMax = 1900, kSyncGapMin = 5000;

static inline uint32_t absu(pulse_t v) { return v < 0 ? (uint32_t) (-(int64_t) v) : (uint32_t) v; }
static inline bool in(uint32_t v, uint32_t lo, uint32_t hi) { return v >= lo && v <= hi; }

bool gate_decode(const pulse_t *p, size_t n, Decoded *out) {
  size_t i = 0;
  while (i < n && p[i] <= 0) i++;  // skip a leading gap
  uint32_t v = 0;
  unsigned bits = 0;
  uint32_t sum = 0;
  while (i + 1 < n && p[i] > 0 && p[i + 1] < 0 && absu(p[i + 1]) < kSyncGapMin) {
    const uint32_t h = (uint32_t) p[i], l = absu(p[i + 1]);
    bool one;
    if (in(h, kShortMin, kShortMax) && in(l, kLongMin, kLongMax)) {
      one = false;
    } else if (in(h, kLongMin, kLongMax) && in(l, kShortMin, kShortMax)) {
      one = true;
    } else {
      return false;
    }
    if (bits >= kGateBits) return false;
    v = (v << 1) | (one ? 1u : 0u);
    sum += h + l;
    bits++;
    i += 2;
  }
  if (bits != kGateBits) return false;
  // what may follow the data: the sync pulse, then the long gap (either may be missing at the end of the buffer)
  if (i < n && p[i] > 0) {
    if (!in((uint32_t) p[i], kShortMin, kShortMax)) return false;
    i++;
  }
  if (i < n) {
    if (p[i] >= 0 || absu(p[i]) < kSyncGapMin || i + 1 != n) return false;
  }
  Decoded d;
  d.proto = Protocol::gate_opening;
  d.nbits = (uint8_t) kGateBits;
  d.address = v >> 4;
  d.code = (uint8_t) (v & 0xF);
  d.name = d.code == kGateDataOpened ? "opened" : nullptr;
  d.unit_us = (uint16_t) (sum / (4 * kGateBits));
  *out = d;
  return true;
}

}  // namespace rfb
