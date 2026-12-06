// SPDX-License-Identifier: GPL-3.0-or-later
#include "lucci_pwm.h"

namespace rfb {

void pwm_encode_frame(PulseWriter &w, uint32_t value, unsigned nbits, uint32_t unit_us, uint32_t gap_units) {
  w.add(true, unit_us);
  for (unsigned i = nbits; i-- > 0;) {
    if ((value >> i) & 1u) {
      w.add(false, unit_us);
      w.add(true, 2 * unit_us);
    } else {
      w.add(false, 2 * unit_us);
      w.add(true, unit_us);
    }
  }
  w.add(false, gap_units * unit_us);
}

static inline uint32_t absu(pulse_t v) { return v < 0 ? (uint32_t) (-(int64_t) v) : (uint32_t) v; }

bool pwm_decode_frame(const pulse_t *p, size_t n, uint32_t *value, unsigned *nbits, uint32_t *unit_us) {
  size_t i = 0;
  while (i < n && p[i] <= 0)
    i++;
  if (i >= n)
    return false;
  const uint32_t sync = (uint32_t) p[i];
  size_t j = i + 1;
  unsigned count = 0;
  uint32_t sum = 0;
  const size_t first = j;
  while (j + 1 < n && p[j] < 0 && p[j + 1] > 0 && absu(p[j]) < 3000) {
    if (count >= 24)
      return false;
    sum += absu(p[j]) + (uint32_t) p[j + 1];
    count++;
    j += 2;
  }
  if (j != n && !(p[j] < 0 && absu(p[j]) >= 3000))
    return false;
  if (count != 12 && count != 23 && count != 24)
    return false;
  const uint32_t t = sum / (3 * count);
  if (t <= 150 || t >= 700 || sync * 2 <= t || sync * 10 >= 18 * t)
    return false;
  uint32_t v = 0;
  for (unsigned b = 0; b < count; b++) {
    const uint32_t lo = absu(p[first + 2 * b]), hi = (uint32_t) p[first + 2 * b + 1];
    const uint32_t s = lo + hi;
    if (s + t < 3 * t || s > 4 * t)
      return false;
    if (lo * 2 <= t || hi * 2 <= t || lo * 10 >= 26 * t || hi * 10 >= 26 * t)
      return false;
    if (lo == hi)
      return false;
    v = (v << 1) | (lo < hi ? 1u : 0u);
  }
  *value = v;
  *nbits = count;
  *unit_us = t;
  return true;
}

}  // namespace rfb
