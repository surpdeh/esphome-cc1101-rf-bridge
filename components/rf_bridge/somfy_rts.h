// SPDX-License-Identifier: GPL-3.0-or-later
// RTS-compatible blind protocol: 56-bit scrambled Manchester frame at 640 us half-bit, 433.42 MHz.
#pragma once
#include "common.h"
#include "params.h"

namespace rfb {

const uint32_t kRtsHalfUs = 640, kRtsWakeHighUs = 10200, kRtsWakeLowUs = 17200, kRtsHwSyncUs = 2500,
               kRtsSwSyncHighUs = 4800, kRtsSwSyncLowUs = 640, kRtsGapUs = 27500;
const unsigned kRtsHwSyncFirst = 2, kRtsHwSyncRepeat = 7;
const uint8_t kRtsDefaultRepeats = 2, kRtsMinRepeats = 0, kRtsMaxRepeats = 32;

bool rts_command_code(const char *name, uint8_t *code);  // my stop up my+up down my+down up+down prog sun+flag flag
const char *rts_command_name(uint8_t code);              // canonical name ("my" for 1); nullptr if unknown
uint8_t rts_default_key(uint16_t counter);                // 0xA0 | ((counter + 1) & 0xF)

void rts_make_plain(uint8_t cmd, uint16_t counter, uint32_t address, uint8_t key, uint8_t plain[7]);  // with checksum
void rts_scramble(const uint8_t plain[7], uint8_t tx[7]);
void rts_descramble(const uint8_t tx[7], uint8_t plain[7]);
bool rts_checksum_ok(const uint8_t plain[7]);

// One first frame (wake-up + 2 hw-sync) then `repeats` repeat frames (7 hw-sync).
struct SomfyEncoder {
  uint8_t tx[7] = {0};
  uint8_t repeats = 0;
  uint8_t sent = 0;
  void begin(const TxParams &p);
  size_t frames_total() const { return (size_t) repeats + 1; }
  size_t frames_sent() const { return sent; }
  bool next_frame(pulse_t *out, size_t cap, size_t *n);
};

// Decodes a burst: finds the software sync (4.8 ms high, +-25%), then 56 Manchester bits (half-bit 640 us, +-25%).
// The buffer may start anywhere before the software sync (wake-up, some or all hardware syncs) and may or may not
// include the trailing gap. checksum_ok reports the nibble checksum; the frame is returned even if it fails.
struct Decoded;
bool rts_decode(const pulse_t *p, size_t n, Decoded *out);

}  // namespace rfb
