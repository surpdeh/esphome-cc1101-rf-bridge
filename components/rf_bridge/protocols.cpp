// SPDX-License-Identifier: GPL-3.0-or-later
#include "protocols.h"

namespace rfb {

void TxSequence::begin(const TxParams &p) {
  proto = p.proto;
  switch (proto) {
    case Protocol::lucci_uc7216t: uc.begin(p); break;
    case Protocol::lucci_213280: t213.begin(p); break;
    case Protocol::somfy_rts: rts.begin(p); break;
    case Protocol::gate_opening:  // receive only
    case Protocol::none: break;
  }
}

size_t TxSequence::frames_total() const {
  switch (proto) {
    case Protocol::lucci_uc7216t: return uc.frames_total();
    case Protocol::lucci_213280: return t213.frames_total();
    case Protocol::somfy_rts: return rts.frames_total();
    case Protocol::gate_opening:  // receive only
    case Protocol::none: break;
  }
  return 0;
}

size_t TxSequence::frames_sent() const {
  switch (proto) {
    case Protocol::lucci_uc7216t: return uc.frames_sent();
    case Protocol::lucci_213280: return t213.frames_sent();
    case Protocol::somfy_rts: return rts.frames_sent();
    case Protocol::gate_opening:  // receive only
    case Protocol::none: break;
  }
  return 0;
}

bool TxSequence::next_frame(pulse_t *out, size_t cap, size_t *n) {
  *n = 0;
  switch (proto) {
    case Protocol::lucci_uc7216t: return uc.next_frame(out, cap, n);
    case Protocol::lucci_213280: return t213.next_frame(out, cap, n);
    case Protocol::somfy_rts: return rts.next_frame(out, cap, n);
    case Protocol::gate_opening:  // receive only
    case Protocol::none: break;
  }
  return false;
}

size_t encode_all(const TxParams &p, pulse_t *out, size_t cap, size_t *bounds, size_t bounds_cap) {
  TxSequence s;
  s.begin(p);
  if (bounds && bounds_cap < s.frames_total() + 1)
    return 0;
  pulse_t frame[kMaxFramePulses];
  size_t total = 0, fi = 0, n = 0;
  if (bounds)
    bounds[fi++] = 0;
  while (s.next_frame(frame, kMaxFramePulses, &n)) {
    if (total + n > cap)
      return 0;
    for (size_t i = 0; i < n; i++)
      out[total + i] = frame[i];
    total += n;
    if (bounds)
      bounds[fi++] = total;
  }
  return total;
}

bool decode_any(const pulse_t *p, size_t n, Decoded *out) {
  for (size_t i = 0; i < n; i++)
    if (p[i] >= 3600 && p[i] <= 6000)
      return rts_decode(p, n, out);
  return gate_decode(p, n, out) || uc_decode(p, n, out) || t213_decode(p, n, out);
}

}  // namespace rfb
