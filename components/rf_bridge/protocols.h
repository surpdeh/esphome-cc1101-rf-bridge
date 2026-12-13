// SPDX-License-Identifier: GPL-3.0-or-later
// Umbrella header: frame-at-a-time transmit sequencer and receive decoder for all protocols.
#pragma once
#include "common.h"
#include "gate_opening.h"
#include "lucci_213280.h"
#include "lucci_uc7216t.h"
#include "params.h"
#include "somfy_rts.h"

namespace rfb {

// Result of decoding a received burst.
struct Decoded {
  Protocol proto = Protocol::none;
  bool truncated = false;     // 213280: first bit lost, remote_id not valid
  bool checksum_ok = true;    // somfy only
  const char *name = nullptr;  // button / command name; nullptr if the code is unknown ("release" for uc7216t code 0)
  uint8_t dip = 0;            // uc7216t, bit layout as TxParams::dip
  uint8_t code = 0;           // button bits / button code / somfy command nibble
  uint8_t key = 0;            // somfy
  uint8_t nbits = 0;          // bits decoded (12, 23, 24, 56)
  uint16_t remote_id = 0;     // 213280 (valid unless truncated)
  uint16_t counter = 0;       // somfy
  uint32_t address = 0;       // somfy; gate_opening: the 20-bit unit id (code = data nibble)
  uint16_t unit_us = 0;       // estimated unit T (Lucci) or 0
};

// Decodes any supported protocol from one burst of signed pulses (Somfy if a ~4.8 ms high pulse is present, else the
// gate sensor, else Lucci; the gate check is strict and goes first because its 24-bit frame also looks like a 213280 one).
bool decode_any(const pulse_t *p, size_t n, Decoded *out);

// Transmit sequence for a validated request; owns no heap. Use begin(), then call next_frame() once per frame
// (for example once per loop() iteration), sending each frame and waiting for its trailing gap.
struct TxSequence {
  Protocol proto = Protocol::none;
  Uc7216tEncoder uc;
  T213Encoder t213;
  SomfyEncoder rts;

  void begin(const TxParams &p);
  size_t frames_total() const;
  size_t frames_sent() const;
  bool done() const { return frames_sent() >= frames_total(); }
  bool next_frame(pulse_t *out, size_t cap, size_t *n);  // cap >= kMaxFramePulses; see Uc7216tEncoder::next_frame
};

// Convenience for tests/tools: all frames concatenated. bounds (optional, bounds_cap >= frames+1) receives the frame
// boundaries like `frame_bounds` in the vectors. Returns the pulse count, or 0 if a buffer is too small.
size_t encode_all(const TxParams &p, pulse_t *out, size_t cap, size_t *bounds, size_t bounds_cap);

}  // namespace rfb
