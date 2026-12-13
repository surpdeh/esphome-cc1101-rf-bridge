// SPDX-License-Identifier: GPL-3.0-or-later
#include "bridge_core.h"

#include <math.h>
#include <string.h>

namespace rfb {

const char *res_err_name(ResErr e) {
  switch (e) {
    case ResErr::ok: return "ok";
    case ResErr::bad_params: return "bad_params";
    case ResErr::unknown_protocol: return "unknown_protocol";
    case ResErr::unknown_button: return "unknown_button";
    case ResErr::out_of_range: return "out_of_range";
    case ResErr::busy: return "busy";
    case ResErr::too_large: return "too_large";
    case ResErr::unsupported: return "unsupported";
  }
  return "bad_params";
}

ResErr res_err_from(Err e) {
  switch (e) {
    case Err::ok: return ResErr::ok;
    case Err::bad_params: return ResErr::bad_params;
    case Err::unknown_protocol: return ResErr::unknown_protocol;
    case Err::unknown_button: return ResErr::unknown_button;
    case Err::out_of_range: return ResErr::out_of_range;
  }
  return ResErr::bad_params;
}

// ---- queue / sequencer ---------------------------------------------------------------------------------------

ResErr BridgeCore::enqueue(const char *id, const TxParams &p) {
  if (count_ >= cap_) return ResErr::busy;
  Slot &s = slots_[(head_ + count_) % kMaxQueue];
  size_t n = id ? strlen(id) : 0;
  if (n > kMaxIdLen) n = kMaxIdLen;
  memcpy(s.id, id, n);
  s.id[n] = 0;
  s.params = p;
  count_++;
  return ResErr::ok;
}

bool BridgeCore::tick(uint32_t now_ms, pulse_t *buf, size_t cap, size_t *n) {
  if (frame_out_ || cap < kMaxFramePulses) return false;
  if (!active_) {
    if (count_ == 0) return false;
    seq_.begin(slots_[head_].params);
    start_ms_ = now_ms;
    active_ = true;
  }
  if (!seq_.next_frame(buf, cap, n)) {
    // cannot happen for a validated request (at least one frame, cap checked); drop it rather than spin
    head_ = (head_ + 1) % kMaxQueue;
    count_--;
    active_ = false;
    return false;
  }
  frame_out_ = true;
  return true;
}

bool BridgeCore::frame_sent(uint32_t now_ms, TxResult *out) {
  if (!frame_out_) return false;
  frame_out_ = false;
  last_activity_ms_ = now_ms;
  ever_active_ = true;
  if (!seq_.done()) return false;
  const Slot &s = slots_[head_];
  memcpy(out->id, s.id, sizeof out->id);
  out->ok = true;
  out->frames = (uint16_t) seq_.frames_total();
  out->ms = now_ms - start_ms_;
  head_ = (head_ + 1) % kMaxQueue;
  count_--;
  active_ = false;
  return true;
}

// ---- receive filtering --------------------------------------------------------------------------------------

const char *rx_drop_reason(const Decoded &d) {
  if (d.proto == Protocol::none) return "no protocol";
  if (d.truncated) return "truncated";
  if (!d.checksum_ok) return "checksum";
  if (!d.name) return "unknown code";
  if (d.proto == Protocol::lucci_uc7216t && d.code == 0) return "release frame";
  return nullptr;
}

uint32_t rx_fingerprint(const Decoded &d) {
  uint32_t h = 2166136261u;
  const uint32_t fields[] = {(uint32_t) d.proto, d.dip, d.code, d.key, d.nbits, d.remote_id, d.counter, d.address};
  for (uint32_t f : fields) {
    for (int i = 0; i < 4; i++) {
      h ^= (f >> (8 * i)) & 0xFF;
      h *= 16777619u;
    }
  }
  return h;
}

bool RxDebounce::accept(uint32_t fp, uint32_t now_ms) {
  Entry *oldest = &e_[0];
  for (unsigned i = 0; i < kN; i++) {
    Entry &e = e_[i];
    if (e.used && e.fp == fp) {
      const bool fresh = (uint32_t)(now_ms - e.ms) >= interval_;
      e.ms = now_ms;
      return fresh;
    }
    if (!e.used) {
      oldest = &e;
    } else if (oldest->used && (uint32_t)(now_ms - e.ms) > (uint32_t)(now_ms - oldest->ms)) {
      oldest = &e;
    }
  }
  oldest->used = true;
  oldest->fp = fp;
  oldest->ms = now_ms;
  return true;
}

// ---- config validation ---------------------------------------------------------------------------------------

bool freq_differs(float a, float b) { return (a > b ? a - b : b - a) > 0.001f; }

bool freq_in_band(double mhz) {
  return (mhz >= 300.0 && mhz <= 348.0) || (mhz >= 387.0 && mhz <= 464.0) || (mhz >= 779.0 && mhz <= 928.0);
}
bool power_in_range(double dbm) { return dbm >= -30.0 && dbm <= 11.0; }

ResErr validate_config(const ConfigRequest &r, bool radio_supported, ConfigParams *out) {
  if (!r.root_is_object || r.unknown_field) return ResErr::bad_params;
  if (r.has_id && (!r.id || !r.id[0] || strlen(r.id) > kMaxIdLen)) return ResErr::bad_params;
  if (!r.has_rx && !r.has_freq && !r.has_power) return ResErr::bad_params;
  if ((r.has_rx && !r.rx_is_bool) || (r.has_freq && !r.freq_is_num) || (r.has_power && !r.power_is_num))
    return ResErr::bad_params;
  if ((r.has_freq || r.has_power) && !radio_supported) return ResErr::unsupported;
  if (r.has_freq && !freq_in_band(r.freq)) return ResErr::out_of_range;
  if (r.has_power && !power_in_range(r.power)) return ResErr::out_of_range;
  ConfigParams p;
  p.set_rx = r.has_rx;
  p.rx = r.rx;
  p.set_freq = r.has_freq;
  p.freq_mhz = (float) r.freq;
  p.set_power = r.has_power;
  p.power_dbm = (float) r.power;
  *out = p;
  return ResErr::ok;
}

// ---- JSON text -----------------------------------------------------------------------------------------------

namespace {

class Writer {
 public:
  Writer(char *buf, size_t cap) : b_(buf), cap_(cap) {}
  void ch(char c) {
    if (n_ + 1 < cap_)
      b_[n_++] = c;
    else
      ovf_ = true;
  }
  void raw(const char *s) {
    while (*s) ch(*s++);
  }
  void str(const char *s) {
    if (!s) s = "";
    ch('"');
    const unsigned char *p = (const unsigned char *) s;
    while (*p) {
      const unsigned char c = *p;
      if (c == '"' || c == '\\') {
        ch('\\');
        ch((char) c);
        p++;
      } else if (c < 0x20 || c == 0x7F) {
        static const char H[] = "0123456789abcdef";
        raw("\\u00");
        ch(H[c >> 4]);
        ch(H[c & 15]);
        p++;
      } else if (c < 0x80) {
        ch((char) c);
        p++;
      } else {
        // validate one UTF-8 sequence (no overlongs, no surrogates, max U+10FFFF); otherwise emit U+FFFD for the byte
        unsigned len = 0;
        uint32_t cp = 0;
        if (c >= 0xC2 && c <= 0xDF) {
          len = 2;
          cp = c & 0x1F;
        } else if (c >= 0xE0 && c <= 0xEF) {
          len = 3;
          cp = c & 0x0F;
        } else if (c >= 0xF0 && c <= 0xF4) {
          len = 4;
          cp = c & 0x07;
        }
        bool good = len != 0;
        for (unsigned i = 1; good && i < len; i++) {
          if ((p[i] & 0xC0) != 0x80)
            good = false;
          else
            cp = (cp << 6) | (p[i] & 0x3F);
        }
        if (good && ((len == 3 && (cp < 0x800 || (cp >= 0xD800 && cp <= 0xDFFF))) ||
                     (len == 4 && (cp < 0x10000 || cp > 0x10FFFF))))
          good = false;
        if (good) {
          for (unsigned i = 0; i < len; i++) ch((char) p[i]);
          p += len;
        } else {
          raw("\\ufffd");
          p++;
        }
      }
    }
    ch('"');
  }
  void u(uint32_t v) {
    char t[11];
    unsigned k = 0;
    do {
      t[k++] = (char) ('0' + v % 10);
      v /= 10;
    } while (v);
    while (k) ch(t[--k]);
  }
  void i(int32_t v) {
    if (v < 0) {
      ch('-');
      u(0u - (uint32_t) v);
    } else {
      u((uint32_t) v);
    }
  }
  // value with up to 3 decimals, trailing zeros dropped (no printf %f: keeps the float printf code out of the image)
  void num3(double v) {
    if (!(v == v) || v > 1e6 || v < -1e6) {
      raw("null");
      return;
    }
    bool neg = v < 0;
    if (neg) v = -v;
    uint32_t milli = (uint32_t) (v * 1000.0 + 0.5);
    if (neg && milli != 0) ch('-');
    u(milli / 1000);
    uint32_t frac = milli % 1000;
    if (frac) {
      ch('.');
      char d[3] = {(char) ('0' + frac / 100), (char) ('0' + frac / 10 % 10), (char) ('0' + frac % 10)};
      unsigned len = 3;
      while (len && d[len - 1] == '0') len--;
      for (unsigned k = 0; k < len; k++) ch(d[k]);
    }
  }
  void key(const char *k) {
    str(k);
    ch(':');
  }
  size_t finish() {
    if (ovf_ || cap_ == 0) return 0;
    b_[n_] = 0;
    return n_;
  }

 private:
  char *b_;
  size_t cap_, n_ = 0;
  bool ovf_ = false;
};

}  // namespace

size_t log_safe(char *out, size_t cap, const char *s) {
  if (cap == 0) return 0;
  size_t n = 0;
  for (const unsigned char *p = (const unsigned char *) (s ? s : ""); *p && n + 1 < cap; p++)
    out[n++] = (*p >= 0x20 && *p < 0x7F) ? (char) *p : '?';
  out[n] = 0;
  return n;
}

size_t json_escape(char *out, size_t cap, const char *s) {
  Writer w(out, cap);
  w.str(s);
  return w.finish();
}

size_t build_tx_result(char *buf, size_t cap, const char *id, bool ok, ResErr err, unsigned frames, uint32_t ms) {
  Writer w(buf, cap);
  w.ch('{');
  if (id) {
    w.key("id");
    w.str(id);
    w.ch(',');
  }
  w.raw(ok ? "\"ok\":true" : "\"ok\":false");
  if (ok) {
    w.raw(",\"frames\":");
    w.u(frames);
    w.raw(",\"ms\":");
    w.u(ms);
  } else {
    w.raw(",\"error\":");
    w.str(res_err_name(err));
  }
  w.ch('}');
  return w.finish();
}

size_t build_rx(char *buf, size_t cap, const Decoded &d, uint32_t ts_ms, bool has_rssi, int rssi_dbm) {
  Writer w(buf, cap);
  char tmp[12];
  w.raw("{\"proto\":");
  w.str(protocol_name(d.proto));
  w.raw(",\"params\":{");
  switch (d.proto) {
    case Protocol::lucci_uc7216t:
      format_dip(d.dip, tmp);
      w.raw("\"dip\":");
      w.str(tmp);
      w.raw(",\"button\":");
      w.str(d.name);
      break;
    case Protocol::lucci_213280:
      format_hex(d.remote_id, 4, tmp);
      w.raw("\"remote_id\":");
      w.str(tmp);
      w.raw(",\"button\":");
      w.str(d.name);
      break;
    case Protocol::somfy_rts:
      format_hex(d.address, 6, tmp);
      w.raw("\"address\":");
      w.str(tmp);
      w.raw(",\"counter\":");
      w.u(d.counter);
      w.raw(",\"command\":");
      w.str(d.name);
      w.raw(",\"key\":");
      w.u(d.key);
      break;
    case Protocol::gate_opening:
      format_hex(d.address, 5, tmp);
      w.raw("\"id\":");
      w.str(tmp);
      w.raw(",\"data\":");
      w.u(d.code);
      break;
    case Protocol::none: break;
  }
  w.ch('}');
  if (has_rssi) {
    w.raw(",\"rssi\":");
    w.i(rssi_dbm);
  }
  w.raw(",\"ts_ms\":");
  w.u(ts_ms);
  w.ch('}');
  return w.finish();
}

// ,"freq_mhz":{"<protocol>":f,...},"rx_freq_mhz":f
static void freq_fields(Writer &w, const FreqPlan &f) {
  w.raw(",\"freq_mhz\":{");
  for (unsigned p = 1; p <= 3; p++) {
    if (p > 1) w.ch(',');
    w.key(protocol_name((Protocol) p));
    w.num3(f.mhz[p - 1]);
  }
  w.raw("},\"rx_freq_mhz\":");
  w.num3(f.rx);
}

static void info_fields(Writer &w, const InfoData &i) {
  w.raw("\"protocols\":[");
  for (unsigned p = 1; p <= 3; p++) {
    if (p > 1) w.ch(',');
    w.str(protocol_name((Protocol) p));
  }
  w.ch(']');
  if (i.has_freq) freq_fields(w, i.freq);
  if (i.has_power) {
    w.raw(",\"power_dbm\":");
    w.num3(i.power_dbm);
  }
  if (i.has_rx) w.raw(i.rx_enabled ? ",\"rx\":true" : ",\"rx\":false");
}

size_t build_info(char *buf, size_t cap, const InfoData &i) {
  Writer w(buf, cap);
  w.raw("{\"version\":");
  w.str(i.version);
  w.ch(',');
  info_fields(w, i);
  w.ch('}');
  return w.finish();
}

size_t build_config_result(char *buf, size_t cap, const char *id, ResErr err, const InfoData *state) {
  Writer w(buf, cap);
  w.ch('{');
  if (id) {
    w.key("id");
    w.str(id);
    w.ch(',');
  }
  if (err == ResErr::ok) {
    w.raw("\"ok\":true");
    if (state) {
      if (state->has_freq) freq_fields(w, state->freq);
      if (state->has_power) {
        w.raw(",\"power_dbm\":");
        w.num3(state->power_dbm);
      }
      if (state->has_rx) w.raw(state->rx_enabled ? ",\"rx\":true" : ",\"rx\":false");
    }
  } else {
    w.raw("\"ok\":false,\"error\":");
    w.str(res_err_name(err));
  }
  w.ch('}');
  return w.finish();
}

}  // namespace rfb
