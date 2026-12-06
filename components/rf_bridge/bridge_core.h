// SPDX-License-Identifier: GPL-3.0-or-later
// Pure C++ core of the rf_bridge component (no ESPHome / Arduino headers, no heap): bounded request queue,
// one-frame-per-tick transmit state machine, rx debouncing, runtime config validation and the hand-written JSON
// builders for tx/result, rx, info and config/result. The ESPHome glue (rf_bridge.cpp) only moves data in and out.
#pragma once
#include <stddef.h>
#include <stdint.h>

#include "protocols.h"

namespace rfb {

const size_t kMaxIdLen = 64;     // request id: 1..64 bytes (checked by validate())
const uint8_t kMaxQueue = 8;     // compile-time upper bound of the queue capacity
// Buffer for one tx/result or config/result text: worst case is a 64-byte id of control characters (6 bytes each).
const size_t kResultBufSize = 512;

// Result codes of tx/result and config/result: the library's Err plus the component's own.
enum class ResErr : uint8_t {
  ok = 0,
  bad_params,
  unknown_protocol,
  unknown_button,
  out_of_range,
  busy,         // queue full (tx) or radio in use (config)
  too_large,    // payload longer than max_payload
  unsupported,  // setting not available in this build (no radio_id)
};
const char *res_err_name(ResErr e);
ResErr res_err_from(Err e);

// ---- radio frequency per protocol -------------------------------------------------------------------------------

// Carrier of each protocol and of the receiver (MHz). The three protocols use different carriers (RTS 433.42, the
// Lucci remotes about 433.98), so the glue retunes the CC1101 once per request, not per frame.
struct FreqPlan {
  float mhz[3];  // indexed by Protocol - 1: lucci_uc7216t, lucci_213280, somfy_rts
  float rx;      // the receiver listens here whenever no request is being sent
  FreqPlan() : mhz{433.98f, 433.98f, 433.42f}, rx(433.98f) {}
  float for_protocol(Protocol p) const {
    return (p >= Protocol::lucci_uc7216t && p <= Protocol::somfy_rts) ? mhz[(int) p - 1] : rx;
  }
  void set_all(float f) { mhz[0] = mhz[1] = mhz[2] = rx = f; }
};
bool freq_differs(float a, float b);  // true if they differ by more than 1 kHz

// Remembers where the radio is tuned so a retune (idle, write FREQ, calibrate: a few ms) only happens when needed.
class FreqTracker {
 public:
  // True if the radio must be retuned to reach mhz (and records it as the new current frequency).
  bool retune_to(float mhz) {
    if (known_ && !freq_differs(cur_, mhz)) return false;
    cur_ = mhz;
    known_ = true;
    return true;
  }
  void set_current(float mhz) { cur_ = mhz; known_ = true; }
  float current() const { return cur_; }

 private:
  float cur_ = 0;
  bool known_ = false;
};

// Completed transmit sequence.
struct TxResult {
  char id[kMaxIdLen + 1];
  bool ok;
  uint16_t frames;
  uint32_t ms;  // from the first tick() of the sequence to the end of its last frame
};

// Bounded FIFO of validated requests plus the sequencer. Capacity counts the request being transmitted.
// Usage per loop() iteration:
//   if (core.tick(now, buf, cap, &n)) { transmit buf[0..n) (blocks for the frame); TxResult r;
//                                       if (core.frame_sent(millis(), &r)) publish(r); }
class BridgeCore {
 public:
  void set_capacity(uint8_t n) { cap_ = n < 1 ? 1 : (n > kMaxQueue ? kMaxQueue : n); }
  uint8_t capacity() const { return cap_; }
  // `id` must be 1..64 bytes (validate() guarantees it). Returns ResErr::ok, or ResErr::busy when the queue is full.
  ResErr enqueue(const char *id, const TxParams &p);
  uint8_t pending() const { return count_; }  // queued + active
  bool active() const { return active_; }
  // Protocol of the request tick() would start next (Protocol::none if the queue is empty or a request is active).
  Protocol next_protocol() const { return (!active_ && count_ > 0) ? slots_[head_].params.proto : Protocol::none; }
  bool has_work() const { return count_ > 0; }
  // Starts the next request if none is active and produces exactly one frame. False if there is nothing to send, a
  // frame is still waiting for frame_sent(), or cap < kMaxFramePulses.
  bool tick(uint32_t now_ms, pulse_t *buf, size_t cap, size_t *n);
  // Call after the frame returned by tick() was transmitted. True when that was the last frame; *out is filled.
  bool frame_sent(uint32_t now_ms, TxResult *out);
  uint32_t last_activity_ms() const { return last_activity_ms_; }  // time of the last frame_sent()
  bool ever_active() const { return ever_active_; }

 private:
  struct Slot {
    char id[kMaxIdLen + 1];
    TxParams params;
  };
  Slot slots_[kMaxQueue];
  uint8_t head_ = 0, count_ = 0, cap_ = 4;
  bool active_ = false, frame_out_ = false, ever_active_ = false;
  TxSequence seq_;
  uint32_t start_ms_ = 0, last_activity_ms_ = 0;
};

// ---- receive side ---------------------------------------------------------------------------------------------

// Reason a decoded burst is not published (nullptr = publish it): truncated, bad checksum, unknown or release code.
const char *rx_drop_reason(const Decoded &d);
uint32_t rx_fingerprint(const Decoded &d);

// Drops repeats of the same frame: a frame equal to one seen less than min_interval ms ago is dropped, and that
// sighting refreshes the entry, so a held button (a frame repeated every few tens of ms) publishes only once.
class RxDebounce {
 public:
  void set_interval(uint32_t ms) { interval_ = ms; }
  bool accept(uint32_t fp, uint32_t now_ms);

 private:
  struct Entry {
    uint32_t fp = 0, ms = 0;
    bool used = false;
  };
  static const unsigned kN = 4;
  Entry e_[kN];
  uint32_t interval_ = 500;
};

// ---- runtime config (config/set) ------------------------------------------------------------------------------

struct ConfigRequest {  // filled by the JSON layer
  bool root_is_object = false;
  bool has_id = false;    // "id" present
  const char *id = nullptr;  // non-null if it is a string
  bool has_rx = false, rx_is_bool = false, rx = false;
  bool has_freq = false, freq_is_num = false;
  double freq = 0;
  bool has_power = false, power_is_num = false;
  double power = 0;
  bool unknown_field = false;
};
struct ConfigParams {
  bool set_rx = false, rx = false;
  bool set_freq = false;
  float freq_mhz = 0;
  bool set_power = false;
  float power_dbm = 0;
};
// radio_supported: the build has a radio_id (frequency / power can be changed). Order: structure, types, support, range.
ResErr validate_config(const ConfigRequest &r, bool radio_supported, ConfigParams *out);
bool freq_in_band(double mhz);   // 300..348, 387..464, 779..928 (CC1101 bands)
bool power_in_range(double dbm);  // -30..11

// ---- JSON builders --------------------------------------------------------------------------------------------
// All write NUL-terminated text into buf and return the length, or 0 if it does not fit. Strings are escaped
// (quote, backslash, control characters; invalid UTF-8 becomes U+FFFD) so the output is always valid JSON.

// id may be nullptr (omitted). frames/ms are only written for ok results.
size_t build_tx_result(char *buf, size_t cap, const char *id, bool ok, ResErr err, unsigned frames, uint32_t ms);
size_t build_rx(char *buf, size_t cap, const Decoded &d, uint32_t ts_ms, bool has_rssi, int rssi_dbm);
struct InfoData {
  const char *version = "";
  bool has_freq = false;
  FreqPlan freq;
  bool has_power = false;
  float power_dbm = 0;
  bool rx_enabled = false;
  bool has_rx = false;  // receiver present
};
size_t build_info(char *buf, size_t cap, const InfoData &i);
// ok result of config/set echoes the effective settings; error results carry just the code.
size_t build_config_result(char *buf, size_t cap, const char *id, ResErr err, const InfoData *state);

// Copies s into out (NUL-terminated, at most cap-1 bytes) for the serial log: every byte that is not printable ASCII
// (control characters such as CR/LF/ESC, DEL, and any byte >= 0x80) becomes '?', so a request id cannot forge log
// lines or inject terminal escape sequences. Returns the length written.
size_t log_safe(char *out, size_t cap, const char *s);

// Appends a JSON string literal (with quotes) for s to out; used by the builders and tested directly.
size_t json_escape(char *out, size_t cap, const char *s);  // returns bytes written (without NUL) or 0 on overflow

}  // namespace rfb
