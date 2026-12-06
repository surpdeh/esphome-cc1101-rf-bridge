// SPDX-License-Identifier: GPL-3.0-or-later
// Self-test scheduler for examples/bench-selftest.yaml (bench / soak firmware, not part of the component).
// Once per second tick() decides which requests to inject this second and fills up to kSlots slots; the YAML then
// injects every used slot with the rf_bridge.inject action (so the real handle_message() path runs). Result lines
// of the component (tag rf_bridge) are counted from the logger callback. Everything is synthetic: Lucci DIP
// 1-1-1-1 / 1-0-1-0, 213280 remote ids 0xFFFF / 0xF00D, RTS addresses 0xABCDEF / 0xA1B2C3.
//
// Serial log lines written here (tag "st", INFO), parsed by tools/bench/analyze_log.py:
//   BOOT n=<boot count> reset='<reason>' info='<exception info>' valid=<s> hostile=<s> ft=<s>
//   INJ <seq> V <payload>                       a valid request (expected result: ok, later)
//   INJ <seq> H <case> exp=<code> <note>        a hostile / invalid request (see tools/bench/selftest_cases.py)
//   INJ <seq> F <case> n=<count> exp=<code>     a flood of <count> requests in one tick (ids f<seq>_<k>)
//   ST up=<s> boot=<n> heap=<B> min=<B> blk=<B> frag=<%> sta=<AP clients> stall=<worst tick delay ms> ok=.. bp=.. uproto=.. ubtn=.. oor=.. busy=.. big=.. uns=..
//      cfg_ok=.. cfg_err=.. inj=<v>/<h>/<f> mism=<n> ctr=<next rts counter>    once a minute
#pragma once
#include <string.h>

#include <string>
#ifdef USE_ESP8266
#include <ESP8266WiFi.h>
#endif

#include "selftest_data.h"

namespace selftest {

static const unsigned kSlots = 14;
static const char *const kNames[8] = {"ok", "bad_params", "unknown_protocol", "unknown_button",
                                      "out_of_range", "busy", "too_large", "unsupported"};

struct Slot {
  bool used = false, cfg = false;
  std::string payload;
};

class State {
 public:
  // schedule (seconds); set from the YAML at boot
  uint32_t valid_period = 45, hostile_period = 30, ft_at = 0;
  // counters (from the component's result lines)
  uint32_t res[8] = {0}, cres[8] = {0};
  uint32_t n_valid = 0, n_hostile = 0, n_flood = 0, mism = 0, seq = 0;
  uint32_t min_heap = 0xFFFFFFFF, stall_ms = 0;
  uint16_t rts_ctr = 0x0100;
  uint32_t boot = 0;

  bool used(unsigned i) const { return i < kSlots && slots_[i].used; }
  bool is_cfg(unsigned i) const { return slots_[i].cfg; }
  const std::string &payload(unsigned i) const { return slots_[i].payload; }
  bool restart_requested() const { return restart_; }

  void begin_inject(unsigned i) {
    exp_ = slots_[i].expect;
    if (i < 2 && log_[i][0]) ESP_LOGI("st", "%s", log_[i]);
  }
  void end_inject(unsigned i) {
    exp_ = 255;
    std::string().swap(slots_[i].payload);  // really release it: clear() keeps the capacity (4 kB after an oversize case)
  }

  void tick(uint32_t ms) {
    const uint32_t s = ms / 1000;
    if (s == last_s_) return;
    // worst loop stall seen by the 1 s tick: how far past its due time it ran (a blocked loop delays every component)
    if (last_ms_ != 0 && (uint32_t) (ms - last_ms_) > 1000 + stall_ms) stall_ms = (uint32_t) (ms - last_ms_) - 1000;
    last_ms_ = ms;
    last_s_ = s;
    for (unsigned i = 0; i < kSlots; i++) {
      slots_[i].used = false;
      slots_[i].expect = 255;
      if (i < 2) log_[i][0] = 0;
    }
    const uint32_t heap = ESP.getFreeHeap();
    if (heap < min_heap) min_heap = heap;
    if (s % 60 == 5) status_(s);
    if (s < 12) return;  // let Wi-Fi AP / radio settle
    // optional one-shot frequency test (bench only): freq_mhz applies to every protocol until reboot, so it ends with one
    if (ft_at && s >= ft_at - 14 && s <= ft_at + 12) {
      freq_test_(s);
      return;
    }
    if (valid_period && s % valid_period == 1) {
      std::string p = valid_(valid_idx_++, ms);
      put_(0, false, p, 255);
      snprintf(log_[0], sizeof log_[0], "INJ %u V %.190s", (unsigned) ++seq, p.c_str());
      n_valid++;
      return;
    }
    if (hostile_period && s % hostile_period == hostile_phase_()) hostile_(ms);
  }

  // Called for every log line (logger on_message): counts the component's result lines.
  void on_log(const char *tag, const char *line) {
    if (strcmp(tag, "rf_bridge") != 0) return;
    // `line` is the whole formatted record: [color]"[W][rf_bridge:109]: " + text + [color reset]. Cut it down to the text.
    const char *msg = strstr(line, "]: ");
    if (msg == nullptr) return;
    msg += 3;
    size_t n = strlen(msg);
    while (n >= 4 && memcmp(msg + n - 4, "\033[0m", 4) == 0) n -= 4;
    while (n > 0 && (msg[n - 1] == '\n' || msg[n - 1] == '\r')) n--;
    char text[200];  // the tail is what matters (result codes are the last word); ids cannot fake it
    const size_t keep = n < sizeof text - 1 ? n : sizeof text - 1;
    memcpy(text, msg + n - keep, keep);
    text[keep] = 0;
    return on_text_(text, keep);
  }

 private:
  void on_text_(const char *msg, size_t n) {
    int code = -1;
    bool cfg = false;
    if (strncmp(msg, "tx ", 3) == 0) {
      if (n > 3 && strcmp(msg + n - 3, " ms") == 0 && strstr(msg, ": ok, ")) {
        code = 0;
      } else {
        for (int c = 1; c < 8; c++) {  // the result code is always the last word of a rejection line (ids cannot fake it)
          char tail[40];
          snprintf(tail, sizeof tail, "rejected: %s", kNames[c]);
          const size_t t = strlen(tail);
          if (n >= t && strcmp(msg + n - t, tail) == 0) {
            code = c;
            break;
          }
        }
      }
    } else if (strncmp(msg, "config: ", 8) == 0) {
      cfg = true;
      const char *r = msg + 8;
      if (strncmp(r, "payload too large", 17) == 0) {
        code = 6;
      } else {
        for (int c = 0; c < 8; c++)
          if (strcmp(r, kNames[c]) == 0) code = c;
      }
    }
    if (code < 0) return;
    (cfg ? cres : res)[code]++;
    if (exp_ != 255 && exp_ != 252) {
      const bool good = exp_ == code || (exp_ == 254 && code != 0) || (exp_ == 253 && (code == 0 || code == 5));
      if (!good) mism++;
    }
  }

 private:
  struct SlotEx : Slot {
    uint8_t expect = 255;
  };
  SlotEx slots_[kSlots];
  char log_[2][240] = {{0}, {0}};  // INJ line of slot 0 / slot 1 (printed right before that slot is injected)
  uint32_t last_ms_ = 0, last_s_ = 0xFFFFFFFF, valid_idx_ = 0, hostile_idx_ = 0, idle_at_ms_ = 0;
  uint8_t exp_ = 255;
  bool restart_ = false;

  uint32_t hostile_phase_() const { return hostile_period > 2 ? hostile_period / 2 + 3 : 0; }

  void put_(unsigned i, bool cfg, const std::string &p, uint8_t expect) {
    slots_[i].used = true;
    slots_[i].cfg = cfg;
    slots_[i].payload = p;
    slots_[i].expect = expect;
  }

  void status_(uint32_t s) {
    ESP_LOGI("st",
             "ST up=%u boot=%u heap=%u min=%u blk=%u frag=%u sta=%u stall=%u ok=%u bp=%u uproto=%u ubtn=%u oor=%u busy=%u big=%u uns=%u "
             "cfg_ok=%u cfg_err=%u inj=%u/%u/%u mism=%u ctr=%u",
             (unsigned) s, (unsigned) boot, (unsigned) ESP.getFreeHeap(), (unsigned) min_heap,
             (unsigned) ESP.getMaxFreeBlockSize(), (unsigned) ESP.getHeapFragmentation(), (unsigned) WiFi.softAPgetStationNum(), (unsigned) stall_ms,
             (unsigned) res[0],
             (unsigned) res[1], (unsigned) res[2], (unsigned) res[3], (unsigned) res[4], (unsigned) res[5],
             (unsigned) res[6], (unsigned) res[7], (unsigned) cres[0],
             (unsigned) (cres[1] + cres[2] + cres[3] + cres[4] + cres[5] + cres[6] + cres[7]), (unsigned) n_valid,
             (unsigned) n_hostile, (unsigned) n_flood, (unsigned) mism, (unsigned) rts_ctr);
  }

  // ---- valid requests ----------------------------------------------------------------------------------------------
  std::string valid_(unsigned i, uint32_t ms) {
    static const char *const UC_B[] = {"HI", "MED", "LOW", "OFF", "LIGHT"};
    static const int UC_R[] = {-1, 1, 2, 5, 10, 3, 60, 15};  // -1 = field omitted (default 20)
    static const char *const T_B[] = {"POWER", "LIGHT", "REVERSE", "SPEED1", "SPEED2", "SPEED3", "SPEED4", "SPEED5", "SPEED6"};
    static const int T_R[] = {-1, 1, 2, 3, 5, 60, 10};  // default 15
    static const char *const R_C[] = {"my", "up", "down", "stop", "my+up", "my+down", "up+down", "prog", "sun+flag", "flag"};
    static const int R_R[] = {-1, 0, 1, 4, 32, 8};  // default 2 (prog: 16 by convention in HA, 2 here)
    char b[220], rep[24];
    const unsigned kind = i % 3, j = i / 3;
    uint32_t est = 0;
    char id[16];
    snprintf(id, sizeof id, "v%u", (unsigned) (seq + 1));
    if (kind == 0) {
      const int r = UC_R[j % 8];
      rep[0] = 0;
      if (r > 0) snprintf(rep, sizeof rep, ",\"repeats\":%d", r);
      snprintf(b, sizeof b, "{\"id\":\"%s\",\"proto\":\"lucci_uc7216t\",\"params\":{\"dip\":\"%s\",\"button\":\"%s\"%s}}", id,
               ((j / 5) & 1) ? "1-0-1-0" : "1-1-1-1", UC_B[j % 5], rep);
      est = ((r > 0 ? r : 20) + 3) * 25 + 200;
    } else if (kind == 1) {
      const int r = T_R[j % 7];
      rep[0] = 0;
      if (r > 0) snprintf(rep, sizeof rep, ",\"repeats\":%d", r);
      snprintf(b, sizeof b, "{\"id\":\"%s\",\"proto\":\"lucci_213280\",\"params\":{\"remote_id\":\"%s\",\"button\":\"%s\"%s}}", id,
               (j & 1) ? "0xFFFF" : "0xF00D", T_B[j % 9], rep);
      est = (r > 0 ? r : 15) * 37 + 200;
    } else {
      const int r = R_R[j % 6];
      char extra[40];
      extra[0] = 0;
      if (r >= 0) snprintf(extra, sizeof extra, ",\"repeats\":%d", r);
      if (j % 13 == 5) snprintf(extra + strlen(extra), sizeof extra - strlen(extra), ",\"key\":171");
      snprintf(b, sizeof b,
               "{\"id\":\"%s\",\"proto\":\"somfy_rts\",\"params\":{\"address\":\"%s\",\"counter\":%u,\"command\":\"%s\"%s}}", id,
               ((j / 10) & 1) ? "0xA1B2C3" : "0xABCDEF", (unsigned) rts_ctr, R_C[j % 10], extra);
      rts_ctr++;
      est = ((r >= 0 ? r : 2) + 1) * 150 + 300;
    }
    idle_at_ms_ = ms + est;
    return b;
  }

  // ---- hostile requests ---------------------------------------------------------------------------------------------
  bool idle_(uint32_t ms) const { return (int32_t) (ms - idle_at_ms_) >= 0; }

  void hostile_(uint32_t ms) {
    using namespace selftest_data;
    selftest_data::Case c;
    memcpy_P(&c, &CASES[hostile_idx_ % N_CASES], sizeof c);
    const bool needs_idle = c.topic == 2 || c.topic == 3 || c.expect == 253 || (c.topic == 1 && c.expect == 5);
    if (needs_idle && !idle_(ms)) return;  // try again at the next hostile tick (same case)
    char note[48];
    memcpy_P(note, BLOB + c.note_off, c.note_len);
    note[c.note_len] = 0;
    const unsigned idx = hostile_idx_ % N_CASES;
    hostile_idx_++;
    std::string pay;
    pay.resize(c.pay_len);
    if (c.pay_len) memcpy_P(&pay[0], BLOB + c.pay_off, c.pay_len);
    if (c.pad) {
      const size_t m = pay.find('\001');
      if (m != std::string::npos) pay.replace(m, 1, std::string(c.pad, 'a'));
    }
    const char *en = c.expect < 8 ? kNames[c.expect] : (c.expect == 255 ? "any" : c.expect == 254 ? "reject" : c.expect == 253 ? "ok|busy" : "flood");
    if (c.topic == 3) {  // flood: 12 valid short requests back to back (queue is 4: expect 4 ok, 8 busy)
      for (unsigned k = 0; k < 12; k++) {
        char b[160];
        snprintf(b, sizeof b,
                 "{\"id\":\"f%u_%u\",\"proto\":\"lucci_213280\",\"params\":{\"remote_id\":\"0xFFFF\",\"button\":\"POWER\",\"repeats\":1}}",
                 (unsigned) (seq + 1), k);
        put_(k, false, b, 252);
      }
      snprintf(log_[0], sizeof log_[0], "INJ %u F %u n=12 exp=ok:4,busy:8 %s", (unsigned) ++seq, idx, note);
      idle_at_ms_ = ms + 1500;
      n_flood++;
      return;
    }
    if (c.topic == 4) {  // 40 rejected requests in one tick
      for (unsigned k = 0; k < 12; k++) put_(k, false, "{\"id\":\"fb\",\"proto\":\"nope\",\"params\":{}}", 2);
      snprintf(log_[0], sizeof log_[0], "INJ %u F %u n=12 exp=unknown_protocol %s", (unsigned) ++seq, idx, note);
      n_flood++;
      return;
    }
    unsigned slot = 0;
    if (c.topic == 2) {  // valid short request first, so the queue is not empty when the config arrives
      char b[160];
      snprintf(b, sizeof b, "{\"id\":\"pre%u\",\"proto\":\"lucci_uc7216t\",\"params\":{\"dip\":\"1-0-1-0\",\"button\":\"OFF\",\"repeats\":1}}",
               (unsigned) (seq + 1));
      put_(0, false, b, 255);
      snprintf(log_[0], sizeof log_[0], "INJ %u V %s", (unsigned) ++seq, b);
      n_valid++;
      slot = 1;
      idle_at_ms_ = ms + 600;
    }
    put_(slot, c.topic != 0, pay, c.expect);
    snprintf(log_[slot], sizeof log_[slot], "INJ %u H %u exp=%s %s", (unsigned) ++seq, idx, en, note);
    n_hostile++;
    if (c.expect == 255 || c.expect == 0) idle_at_ms_ = ms + 800;  // may be accepted and transmit
  }

  void freq_test_(uint32_t s) {
    const uint32_t t = s - (ft_at - 14);  // 0..26
    char b[200];
    if (t == 14) {
      put_(0, true, "{\"id\":\"ft0\",\"freq_mhz\":433.9}", 0);
      snprintf(log_[0], sizeof log_[0], "INJ %u H 9999 exp=ok freq test: config freq_mhz 433.9", (unsigned) ++seq);
    } else if (t == 17) {
      snprintf(b, sizeof b, "{\"id\":\"ft1\",\"proto\":\"lucci_uc7216t\",\"params\":{\"dip\":\"1-1-1-1\",\"button\":\"HI\",\"repeats\":10}}");
      put_(0, false, b, 255);
      snprintf(log_[0], sizeof log_[0], "INJ %u V %s", (unsigned) ++seq, b);
    } else if (t == 20) {
      snprintf(b, sizeof b, "{\"id\":\"ft2\",\"proto\":\"somfy_rts\",\"params\":{\"address\":\"0xABCDEF\",\"counter\":%u,\"command\":\"up\",\"repeats\":2}}", (unsigned) rts_ctr++);
      put_(0, false, b, 255);
      snprintf(log_[0], sizeof log_[0], "INJ %u V %s", (unsigned) ++seq, b);
    } else if (t == 25) {
      ESP_LOGI("st", "PLANNED_RESTART after the frequency test (every protocol was on 433.9 MHz since ft0)");
    } else if (t == 26) {
      restart_ = true;
    }
  }
};

inline State &S() {
  static State s;
  return s;
}

}  // namespace selftest
