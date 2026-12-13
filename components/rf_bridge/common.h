// SPDX-License-Identifier: GPL-3.0-or-later
// Common types for the pure C++ protocol library (no ESPHome / Arduino dependency, no heap).
#pragma once
#include <stddef.h>
#include <stdint.h>

namespace rfb {

// One pulse: signed microseconds, positive = carrier on (high), negative = off (low).
// Same convention as ESPHome remote_transmitter / remote_receiver raw data.
typedef int32_t pulse_t;

enum class Err : uint8_t { ok = 0, bad_params, unknown_protocol, unknown_button, out_of_range };
const char *err_name(Err e);  // "ok", "bad_params", "unknown_protocol", "unknown_button", "out_of_range"

enum class Protocol : uint8_t { none = 0, lucci_uc7216t, lucci_213280, somfy_rts, gate_opening };
const char *protocol_name(Protocol p);         // "" for none
Protocol protocol_from_name(const char *name);  // transmit protocols only (case-sensitive); none if unknown, and for the receive-only gate_opening

// Largest number of pulses one frame can need (Somfy repeat frame: 14 hw-sync pulses + 2 sw-sync + 112
// half-bit pulses + 1 gap = 129 worst case). Callers pass a buffer of at least this many pulse_t (516 bytes).
const size_t kMaxFramePulses = 129;

// Name <-> code table entry used by the button / command tables.
struct NameCode {
  const char *name;
  uint8_t code;
};

// Writes pulses into a caller buffer, merging adjacent pulses of the same level (as the vectors do).
class PulseWriter {
 public:
  PulseWriter(pulse_t *out, size_t cap) : out_(out), cap_(cap) {}
  void add(bool high, uint32_t us) {
    const pulse_t v = high ? (pulse_t) us : -(pulse_t) us;
    if (n_ > 0 && (out_[n_ - 1] > 0) == high) {
      out_[n_ - 1] += v;
    } else if (n_ < cap_) {
      out_[n_++] = v;
    } else {
      overflow_ = true;
    }
  }
  size_t size() const { return n_; }
  bool overflow() const { return overflow_; }

 private:
  pulse_t *out_;
  size_t cap_;
  size_t n_ = 0;
  bool overflow_ = false;
};

}  // namespace rfb
