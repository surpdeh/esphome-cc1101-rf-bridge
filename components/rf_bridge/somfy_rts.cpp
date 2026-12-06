// SPDX-License-Identifier: GPL-3.0-or-later
#include "somfy_rts.h"

#include <string.h>

#include "protocols.h"

namespace rfb {

static const NameCode kCommands[] = {{"my", 0x1},      {"stop", 0x1},     {"up", 0x2},       {"my+up", 0x3},
                                     {"down", 0x4},    {"my+down", 0x5},  {"up+down", 0x6},  {"prog", 0x8},
                                     {"sun+flag", 0x9}, {"flag", 0xA}};

bool rts_command_code(const char *name, uint8_t *code) {
  if (!name)
    return false;
  for (size_t i = 0; i < sizeof(kCommands) / sizeof(kCommands[0]); i++)
    if (strcmp(name, kCommands[i].name) == 0) {
      *code = kCommands[i].code;
      return true;
    }
  return false;
}

const char *rts_command_name(uint8_t code) {
  // first match wins, so code 1 is "my" (not the "stop" alias)
  for (size_t i = 0; i < sizeof(kCommands) / sizeof(kCommands[0]); i++)
    if (kCommands[i].code == code)
      return kCommands[i].name;
  return nullptr;
}

uint8_t rts_default_key(uint16_t counter) { return (uint8_t) (0xA0 | ((counter + 1) & 0xF)); }

static uint8_t nibble_xor(const uint8_t b[7]) {
  uint8_t x = 0;
  for (int i = 0; i < 7; i++)
    x ^= (uint8_t) ((b[i] >> 4) ^ (b[i] & 0xF));
  return x & 0xF;
}

void rts_make_plain(uint8_t cmd, uint16_t counter, uint32_t address, uint8_t key, uint8_t plain[7]) {
  plain[0] = key;
  plain[1] = (uint8_t) ((cmd & 0xF) << 4);
  plain[2] = (uint8_t) (counter >> 8);
  plain[3] = (uint8_t) (counter & 0xFF);
  plain[4] = (uint8_t) (address & 0xFF);
  plain[5] = (uint8_t) ((address >> 8) & 0xFF);
  plain[6] = (uint8_t) ((address >> 16) & 0xFF);
  plain[1] |= nibble_xor(plain);  // makes the XOR of all 14 nibbles zero
}

void rts_scramble(const uint8_t plain[7], uint8_t tx[7]) {
  tx[0] = plain[0];
  for (int i = 1; i < 7; i++)
    tx[i] = (uint8_t) (plain[i] ^ tx[i - 1]);
}

void rts_descramble(const uint8_t tx[7], uint8_t plain[7]) {
  plain[0] = tx[0];
  for (int i = 1; i < 7; i++)
    plain[i] = (uint8_t) (tx[i] ^ tx[i - 1]);
}

bool rts_checksum_ok(const uint8_t plain[7]) { return nibble_xor(plain) == 0; }

void SomfyEncoder::begin(const TxParams &p) {
  uint8_t plain[7];
  rts_make_plain(p.code, p.counter, p.address, p.key, plain);
  rts_scramble(plain, tx);
  repeats = p.repeats;
  sent = 0;
}

bool SomfyEncoder::next_frame(pulse_t *out, size_t cap, size_t *n) {
  *n = 0;
  if (sent >= frames_total() || cap < kMaxFramePulses)
    return false;
  const bool first = sent == 0;
  PulseWriter w(out, cap);
  if (first) {
    w.add(true, kRtsWakeHighUs);
    w.add(false, kRtsWakeLowUs);
  }
  for (unsigned i = first ? kRtsHwSyncFirst : kRtsHwSyncRepeat; i > 0; i--) {
    w.add(true, kRtsHwSyncUs);
    w.add(false, kRtsHwSyncUs);
  }
  w.add(true, kRtsSwSyncHighUs);
  w.add(false, kRtsSwSyncLowUs);
  for (int byte = 0; byte < 7; byte++)
    for (int bit = 7; bit >= 0; bit--) {
      const bool one = (tx[byte] >> bit) & 1;  // 1 = low then high, 0 = high then low
      w.add(!one, kRtsHalfUs);
      w.add(one, kRtsHalfUs);
    }
  w.add(false, kRtsGapUs);
  *n = w.size();
  sent++;
  return true;
}

static inline uint32_t absu(pulse_t v) { return v < 0 ? (uint32_t) (-(int64_t) v) : (uint32_t) v; }

bool rts_decode(const pulse_t *p, size_t n, Decoded *out) {
  size_t i = 0;
  while (i < n && !(p[i] >= 3600 && p[i] <= 6000))
    i++;
  if (i >= n)
    return false;
  uint8_t hb[112];  // half-bit levels
  unsigned nh = 0;
  bool first = true;
  for (size_t j = i + 1; j < n && nh < 112; j++) {
    const bool high = p[j] > 0;
    const uint32_t d = absu(p[j]);
    unsigned k;
    if (d < 400)
      return false;
    else if (d < 960)
      k = 1;
    else if (d <= 1700)
      k = 2;
    else if (!high && nh == 111) {  // the closing low of a final 0 bit merged into the gap
      hb[nh++] = 0;
      break;
    } else {
      return false;
    }
    if (first) {  // the low after the software sync high is its 640 us tail, possibly merged with a first-bit low
      if (high)
        return false;
      first = false;
      k--;
    }
    for (; k > 0 && nh < 112; k--)
      hb[nh++] = high ? 1 : 0;
  }
  if (nh == 111)  // buffer ended before the closing low of a final 0 bit
    hb[nh++] = 0;
  if (nh != 112)
    return false;
  uint8_t tx[7] = {0};
  for (unsigned b = 0; b < 56; b++) {
    const uint8_t a = hb[2 * b], c = hb[2 * b + 1];
    if (a == c)
      return false;
    if (c)  // low then high = 1
      tx[b / 8] |= (uint8_t) (0x80 >> (b % 8));
  }
  uint8_t plain[7];
  rts_descramble(tx, plain);
  Decoded d;
  d.proto = Protocol::somfy_rts;
  d.key = plain[0];
  d.code = (uint8_t) (plain[1] >> 4);
  d.name = rts_command_name(d.code);
  d.checksum_ok = rts_checksum_ok(plain);
  d.counter = (uint16_t) ((plain[2] << 8) | plain[3]);
  d.address = (uint32_t) plain[4] | ((uint32_t) plain[5] << 8) | ((uint32_t) plain[6] << 16);
  d.nbits = 56;
  *out = d;
  return true;
}

}  // namespace rfb
