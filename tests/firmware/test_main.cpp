// SPDX-License-Identifier: GPL-3.0-or-later
// Host tests for components/rf_bridge/protocols (no framework). Vectors come from generated/vectors_data.h.
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "generated/vectors_data.h"
#include "protocols.h"

using namespace rfb;

static unsigned g_checks = 0, g_fail = 0;
#define CHECK(cond, ...)                                  \
  do {                                                    \
    g_checks++;                                           \
    if (!(cond)) {                                        \
      if (++g_fail <= 40) {                               \
        printf("FAIL %s:%d: %s: ", __FILE__, __LINE__, #cond); \
        printf(__VA_ARGS__);                              \
        printf("\n");                                     \
      }                                                   \
    }                                                     \
  } while (0)

// ---- deterministic PRNG (xorshift32) -------------------------------------------------------------
static uint32_t g_rng = 0x2545F491u;
static uint32_t rnd() {
  g_rng ^= g_rng << 13;
  g_rng ^= g_rng >> 17;
  g_rng ^= g_rng << 5;
  return g_rng;
}
static uint32_t rnd_below(uint32_t n) { return n ? rnd() % n : 0; }

// ---- helpers --------------------------------------------------------------------------------------
static void hex_str(const uint8_t *b, size_t n, char *out) {
  static const char H[] = "0123456789ABCDEF";
  for (size_t i = 0; i < n; i++) {
    out[2 * i] = H[b[i] >> 4];
    out[2 * i + 1] = H[b[i] & 15];
  }
  out[2 * n] = 0;
}

static Value opt_str(const char *s) { return s ? Value::make_str(s) : Value(); }
static Value opt_int(int32_t v) { return v == vec::kAbsent ? Value() : Value::make_int(v); }

static void build_request(const vec::Vec &v, TxRequest *r) {
  r->root_is_object = true;
  r->set_top("id", Value::make_str("x"));
  r->set_top("proto", Value::make_str(v.proto));
  r->set_top("params", Value::make_object());
  if (v.dip) r->set_param("dip", opt_str(v.dip));
  if (v.button) r->set_param("button", opt_str(v.button));
  if (v.remote_id) r->set_param("remote_id", opt_str(v.remote_id));
  if (v.address) r->set_param("address", opt_str(v.address));
  if (v.command) r->set_param("command", opt_str(v.command));
  if (v.counter != vec::kAbsent) r->set_param("counter", opt_int(v.counter));
  if (v.repeats_param != vec::kAbsent) r->set_param("repeats", opt_int(v.repeats_param));
  if (v.key_param != vec::kAbsent) r->set_param("key", opt_int(v.key_param));
}

static size_t g_max_frame = 0;
static unsigned g_fuzz_iters = 20000;

// (a) encoders are byte-identical to the vectors, frame by frame
static void test_encode() {
  for (unsigned i = 0; i < vec::kNumVectors; i++) {
    const vec::Vec &v = vec::kVectors[i];
    TxRequest r;
    build_request(v, &r);
    TxParams p;
    Err e = validate(r, &p);
    CHECK(e == Err::ok, "%s: validate -> %s", v.id, err_name(e));
    if (e != Err::ok) continue;
    CHECK(p.repeats == v.repeats, "%s: repeats %d vs %d", v.id, p.repeats, v.repeats);
    TxSequence s;
    s.begin(p);
    CHECK(s.frames_total() == v.nframes, "%s: frames_total %zu vs %u", v.id, s.frames_total(), v.nframes);
    pulse_t buf[kMaxFramePulses];
    size_t n = 0, f = 0;
    CHECK(!s.next_frame(buf, kMaxFramePulses - 1, &n) && n == 0 && s.frames_sent() == 0, "%s: small cap", v.id);
    while (s.next_frame(buf, kMaxFramePulses, &n)) {
      CHECK(f < v.nframes, "%s: too many frames", v.id);
      if (f >= v.nframes) break;
      const size_t want = v.bounds[f + 1] - v.bounds[f];
      CHECK(n == want, "%s frame %zu: %zu pulses vs %zu", v.id, f, n, want);
      if (n > g_max_frame) g_max_frame = n;
      for (size_t k = 0; k < n && k < want; k++)
        if (buf[k] != v.pulses[v.bounds[f] + k]) {
          CHECK(false, "%s frame %zu pulse %zu: %d vs %d", v.id, f, k, (int) buf[k], v.pulses[v.bounds[f] + k]);
          break;
        }
      CHECK(n > 0 && buf[0] > 0 && buf[n - 1] < 0, "%s frame %zu: must start high and end low", v.id, f);
      f++;
    }
    CHECK(f == v.nframes && s.done(), "%s: sent %zu frames", v.id, f);
    CHECK(!s.next_frame(buf, kMaxFramePulses, &n) && n == 0, "%s: extra frame", v.id);
    // logical frame bytes
    char hs[32];
    if (p.proto == Protocol::lucci_uc7216t) {
      const uint8_t b[2] = {(uint8_t) (s.uc.value >> 8), (uint8_t) s.uc.value};
      const uint8_t rb[2] = {(uint8_t) (s.uc.release_value >> 8), (uint8_t) s.uc.release_value};
      hex_str(b, 2, hs);
      CHECK(strcmp(hs, v.frame_bytes) == 0, "%s: frame_bytes %s vs %s", v.id, hs, v.frame_bytes);
      hex_str(rb, 2, hs);
      CHECK(strcmp(hs, v.release_frame_bytes) == 0, "%s: release bytes", v.id);
    } else if (p.proto == Protocol::lucci_213280) {
      const uint8_t b[3] = {(uint8_t) (s.t213.value >> 16), (uint8_t) (s.t213.value >> 8), (uint8_t) s.t213.value};
      hex_str(b, 3, hs);
      CHECK(strcmp(hs, v.frame_bytes) == 0, "%s: frame_bytes %s vs %s", v.id, hs, v.frame_bytes);
    } else {
      hex_str(s.rts.tx, 7, hs);
      CHECK(strcmp(hs, v.frame_bytes) == 0, "%s: frame_bytes %s vs %s", v.id, hs, v.frame_bytes);
      uint8_t plain[7];
      rts_descramble(s.rts.tx, plain);
      hex_str(plain, 7, hs);
      CHECK(strcmp(hs, v.plain_bytes) == 0, "%s: plain_bytes %s vs %s", v.id, hs, v.plain_bytes);
      CHECK(rts_checksum_ok(plain), "%s: checksum", v.id);
    }
    // convenience concatenation
    static pulse_t all[8192];
    static size_t bounds[80];
    const size_t total = encode_all(p, all, 8192, bounds, 80);
    CHECK(total == v.npulses, "%s: encode_all total %zu vs %u", v.id, total, v.npulses);
    bool same = total == v.npulses;
    for (size_t k = 0; same && k < total; k++) same = all[k] == v.pulses[k];
    CHECK(same, "%s: encode_all content", v.id);
    for (unsigned k = 0; k <= v.nframes && total == v.npulses; k++)
      CHECK(bounds[k] == v.bounds[k], "%s: bounds[%u]", v.id, k);
    CHECK(encode_all(p, all, 10, nullptr, 0) == 0, "%s: encode_all overflow", v.id);
  }
  // worst-case Somfy frames: scan data patterns that avoid merges (all 0, all 1, alternating)
  static const uint8_t pats[] = {0x00, 0xFF, 0x55, 0xAA, 0x0F, 0xF0, 0x33, 0xCC};
  for (unsigned k = 0; k < sizeof(pats); k++) {
    SomfyEncoder e;
    memset(e.tx, pats[k], 7);
    e.repeats = 1;
    pulse_t fb[kMaxFramePulses];
    size_t n;
    while (e.next_frame(fb, kMaxFramePulses, &n)) {
      CHECK(n <= kMaxFramePulses, "somfy pattern %02X frame %zu", pats[k], n);
      if (n > g_max_frame) g_max_frame = n;
    }
    CHECK(e.frames_sent() == 2, "somfy pattern %02X overflowed the buffer", pats[k]);
  }
  CHECK(g_max_frame <= kMaxFramePulses, "max frame %zu", g_max_frame);
  printf("  max pulses in any frame (vectors + worst-case patterns): %zu (kMaxFramePulses = %zu)\n", g_max_frame, (size_t) kMaxFramePulses);
}

// (b) invalid vectors
static Value to_value(const vec::Field &f) {
  switch (f.kind) {
    case 1: return Value::make_str(f.str);
    case 2: return Value::make_int(f.num);
    case 3: return Value::make_object();
    default: return Value::make_other();
  }
}

static void test_invalid() {
  for (unsigned i = 0; i < vec::kNumInvalid; i++) {
    const vec::InvalidCase &c = vec::kInvalid[i];
    TxRequest r;
    r.root_is_object = c.root_is_object;
    for (uint32_t k = 0; k < c.ntop; k++) r.set_top(c.top[k].key, to_value(c.top[k]));
    for (uint32_t k = 0; k < c.nparams; k++) r.set_param(c.params[k].key, to_value(c.params[k]));
    TxParams p;
    const Err e = validate(r, &p);
    CHECK(strcmp(err_name(e), c.expect) == 0, "%s (%s): got %s, want %s", c.id, c.note, err_name(e), c.expect);
  }
  // the unknown-field flag also covers a params key that belongs to another protocol
  TxRequest r;
  r.root_is_object = true;
  r.set_top("id", Value::make_str("a"));
  r.set_top("proto", Value::make_str("lucci_uc7216t"));
  r.set_top("params", Value::make_object());
  r.set_param("dip", Value::make_str("1-1-1-1"));
  r.set_param("button", Value::make_str("HI"));
  TxParams p;
  CHECK(validate(r, &p) == Err::ok, "baseline");
  CHECK(p.repeats == 20 && p.dip == 15 && p.code == 0x20, "defaults");
  r.set_param("nope", Value::make_int(1));
  CHECK(validate(r, &p) == Err::bad_params, "unknown param key");
}

// (c) round trips
static bool decoded_matches(const vec::Vec &v, const Decoded &d, size_t frame, bool release_frame, char *why) {
  uint32_t u = 0;
  if (strcmp(v.proto, "lucci_uc7216t") == 0) {
    char dip[8];
    format_dip(d.dip, dip);
    const char *want = release_frame ? "release" : v.button;
    if (d.proto != Protocol::lucci_uc7216t || strcmp(dip, v.dip) != 0 || !d.name || strcmp(d.name, want) != 0) {
      snprintf(why, 80, "uc frame %zu: %s %s", frame, dip, d.name ? d.name : "(null)");
      return false;
    }
  } else if (strcmp(v.proto, "lucci_213280") == 0) {
    parse_hex(v.remote_id, &u);
    if (d.proto != Protocol::lucci_213280 || d.truncated || d.remote_id != u || !d.name || strcmp(d.name, v.button) != 0) {
      snprintf(why, 80, "213280 frame %zu: id %04X", frame, d.remote_id);
      return false;
    }
  } else {
    uint32_t a = 0;
    parse_hex(v.address, &a);
    const char *want = strcmp(v.command, "stop") == 0 ? "my" : v.command;
    const uint8_t key = v.key_param != vec::kAbsent ? (uint8_t) v.key_param : rts_default_key((uint16_t) v.counter);
    if (d.proto != Protocol::somfy_rts || !d.checksum_ok || d.address != a || d.counter != v.counter ||
        d.key != key || !d.name || strcmp(d.name, want) != 0) {
      snprintf(why, 80, "rts frame %zu: addr %06X ctr %u key %02X", frame, (unsigned) d.address, d.counter, d.key);
      return false;
    }
  }
  return true;
}

static void test_roundtrip() {
  for (unsigned i = 0; i < vec::kNumVectors; i++) {
    const vec::Vec &v = vec::kVectors[i];
    const bool uc = strcmp(v.proto, "lucci_uc7216t") == 0, rts = strcmp(v.proto, "somfy_rts") == 0;
    for (uint32_t f = 0; f < v.nframes; f++) {
      pulse_t buf[kMaxFramePulses];
      const uint32_t n = v.bounds[f + 1] - v.bounds[f];
      for (uint32_t k = 0; k < n; k++) buf[k] = v.pulses[v.bounds[f] + k];
      Decoded d;
      char why[80] = "";
      const bool release = uc && f >= (uint32_t) v.repeats;
      bool ok = decode_any(buf, n, &d);
      CHECK(ok && decoded_matches(v, d, f, release, why), "%s: decode %s", v.id, why);
      if (rts && ok) {
        // as remote_receiver may deliver it: without the trailing gap; without wake-up and hw-sync; both
        Decoded d2;
        CHECK(decode_any(buf, n - 1, &d2) && decoded_matches(v, d2, f, false, why), "%s: no gap %s", v.id, why);
        uint32_t s0 = 0;
        while (buf[s0] < 3600 || buf[s0] > 6000) s0++;
        CHECK(decode_any(buf + s0, n - s0, &d2) && decoded_matches(v, d2, f, false, why), "%s: from sw sync %s", v.id, why);
        CHECK(decode_any(buf + s0, n - s0 - 1, &d2) && decoded_matches(v, d2, f, false, why), "%s: sw sync no gap", v.id);
        // concatenated frames: only the first is decoded, the rest ignored
        CHECK(!decode_any(buf, s0, &d2), "%s: hw sync only must not decode", v.id);
      }
      if (!uc && !rts && f == 0 && n > 3) {
        // 213280: first bit lost (sync + 23 bit pairs): button still decoded, remote id flagged invalid
        pulse_t t[kMaxFramePulses];
        t[0] = buf[0];
        for (uint32_t k = 3; k < n; k++) t[k - 2] = buf[k];
        Decoded d3;
        CHECK(decode_any(t, n - 2, &d3) && d3.truncated && d3.nbits == 23 && d3.name && strcmp(d3.name, v.button) == 0,
              "%s: truncated", v.id);
      }
    }
  }
}

// (d) timing jitter
static void test_jitter(unsigned percent, unsigned trials) {
  unsigned fails = 0, runs = 0;
  for (unsigned i = 0; i < vec::kNumVectors; i++) {
    const vec::Vec &v = vec::kVectors[i];
    const bool uc = strcmp(v.proto, "lucci_uc7216t") == 0;
    const uint32_t picks[2] = {0, v.nframes - 1};
    for (unsigned pi = 0; pi < 2; pi++) {
      const uint32_t f = picks[pi];
      const uint32_t n = v.bounds[f + 1] - v.bounds[f];
      for (unsigned t = 0; t < trials; t++) {
        pulse_t buf[kMaxFramePulses];
        for (uint32_t k = 0; k < n; k++) {
          const int32_t base = v.pulses[v.bounds[f] + k];
          const int32_t span = (int32_t) (2 * percent + 1);
          const int32_t pct = 100 + (int32_t) rnd_below((uint32_t) span) - (int32_t) percent;
          buf[k] = (int32_t) ((int64_t) base * pct / 100);
        }
        // the trailing gap is not timing critical: keep it long
        Decoded d;
        char why[80] = "";
        runs++;
        if (!decode_any(buf, n, &d) || !decoded_matches(v, d, f, uc && f >= (uint32_t) v.repeats, why)) {
          if (++fails <= 5) printf("  jitter +-%u%% failed: %s frame %u %s\n", percent, v.id, f, why);
        }
      }
    }
  }
  CHECK(fails == 0, "jitter +-%u%%: %u of %u decodes failed", percent, fails, runs);
  printf("  jitter +-%u%%: %u decodes, %u failures\n", percent, runs, fails);
}

// (e) fuzz
static void check_decoded(const Decoded &d) {
  CHECK(d.proto != Protocol::none, "decoded proto none");
  switch (d.proto) {
    case Protocol::lucci_uc7216t: CHECK(d.nbits == 12 && d.dip <= 15 && d.code <= 63, "uc fields"); break;
    case Protocol::lucci_213280: CHECK((d.nbits == 24 || d.nbits == 23) && d.truncated == (d.nbits == 23), "213 fields"); break;
    case Protocol::somfy_rts: CHECK(d.nbits == 56 && d.code <= 15 && d.address <= 0xFFFFFF, "rts fields"); break;
    default: break;
  }
}

static int32_t rand_pulse() {
  switch (rnd_below(6)) {
    case 0: return (int32_t) rnd();                      // anything, including INT32_MIN
    case 1: return (int32_t) rnd_below(60000) - 30000;
    case 2: return (rnd() & 1 ? 1 : -1) * (int32_t) (300 + rnd_below(800));
    case 3: return (rnd() & 1 ? 1 : -1) * (int32_t) (500 + rnd_below(1300));
    case 4: return (rnd() & 1 ? 1 : -1) * (int32_t) (4000 + rnd_below(2500));
    default: return 0;
  }
}

static void test_fuzz(unsigned iters) {
  static pulse_t buf[512];
  unsigned decoded = 0;
  for (unsigned it = 0; it < iters; it++) {
    size_t n;
    if (rnd_below(3) == 0) {  // pure random
      n = rnd_below(400);
      for (size_t k = 0; k < n; k++) buf[k] = rand_pulse();
    } else {  // a real frame, mutated
      const vec::Vec &v = vec::kVectors[rnd_below(vec::kNumVectors)];
      const uint32_t f = rnd_below(v.nframes);
      n = v.bounds[f + 1] - v.bounds[f];
      for (size_t k = 0; k < n; k++) buf[k] = v.pulses[v.bounds[f] + k];
      const unsigned muts = rnd_below(4);
      for (unsigned m = 0; m < muts && n > 0; m++) {
        const size_t at = rnd_below((uint32_t) n);
        switch (rnd_below(5)) {
          case 0: buf[at] = rand_pulse(); break;
          case 1: buf[at] = -buf[at]; break;
          case 2:  // delete
            for (size_t k = at + 1; k < n; k++) buf[k - 1] = buf[k];
            n--;
            break;
          case 3:  // truncate
            n = at;
            break;
          default:  // insert
            if (n < 500) {
              for (size_t k = n; k > at; k--) buf[k] = buf[k - 1];
              buf[at] = rand_pulse();
              n++;
            }
        }
      }
    }
    Decoded d;
    if (decode_any(buf, n, &d)) {
      decoded++;
      check_decoded(d);
    }
    Decoded d2;
    if (uc_decode(buf, n, &d2)) check_decoded(d2);
    if (t213_decode(buf, n, &d2)) check_decoded(d2);
    if (rts_decode(buf, n, &d2)) check_decoded(d2);
  }
  printf("  fuzz decoders: %u iterations, %u decoded as something\n", iters, decoded);

  // random requests
  static const char *protos[] = {"lucci_uc7216t", "lucci_213280", "somfy_rts", "foo", "", "LUCCI_UC7216T"};
  static const char *strs[] = {"1-0-1-1", "0-0-0-0", "2-0-0-0", "0x1234", "0xFFFFFF", "0x1000000", "0x", "0xGG", "HI", "OFF",
                               "POWER", "SPEED6", "up", "stop", "my+up", "prog", "", "x", "0x123456789", "1-1-1-1-1"};
  static const char *keys[] = {"dip", "button", "remote_id", "address", "counter", "command", "repeats", "key", "zzz"};
  unsigned accepted = 0;
  for (unsigned it = 0; it < iters; it++) {
    TxRequest r;
    r.root_is_object = rnd_below(20) != 0;
    char idbuf[80];
    const unsigned idlen = rnd_below(75);
    for (unsigned k = 0; k < idlen; k++) idbuf[k] = (char) ('a' + rnd_below(26));
    idbuf[idlen] = 0;
    if (rnd_below(10)) r.set_top("id", Value::make_str(idbuf));
    if (rnd_below(10)) r.set_top("proto", rnd_below(10) ? Value::make_str(protos[rnd_below(3 + rnd_below(4))]) : Value::make_int(7));
    if (rnd_below(10)) r.set_top("params", rnd_below(10) ? Value::make_object() : Value::make_other());
    const unsigned nf = rnd_below(7);
    for (unsigned k = 0; k < nf; k++) {
      Value v;
      switch (rnd_below(5)) {
        case 0: v = Value::make_int((int64_t) (int32_t) rnd()); break;
        case 1: v = Value::make_int((int64_t) rnd_below(70000) - 2); break;
        case 2: v = Value::make_other(); break;
        default: v = Value::make_str(strs[rnd_below(sizeof(strs) / sizeof(strs[0]))]);
      }
      r.set_param(keys[rnd_below(sizeof(keys) / sizeof(keys[0]))], v);
    }
    TxParams p;
    if (validate(r, &p) == Err::ok) {
      accepted++;
      // anything accepted must encode without overflow and decode back
      TxSequence s;
      s.begin(p);
      pulse_t fb[kMaxFramePulses];
      size_t n = 0, frames = 0;
      while (s.next_frame(fb, kMaxFramePulses, &n)) {
        frames++;
        CHECK(n > 0 && n <= kMaxFramePulses, "frame size %zu", n);
        Decoded d;
        CHECK(decode_any(fb, n, &d) && d.proto == p.proto, "accepted request does not round-trip");
      }
      CHECK(frames == s.frames_total(), "frame count");
    }
  }
  // near-valid requests: right fields, values drawn from valid and invalid pools
  for (unsigned it = 0; it < iters; it++) {
    const unsigned pr = rnd_below(3);
    TxRequest r;
    r.root_is_object = true;
    r.set_top("id", Value::make_str("fz"));
    r.set_top("proto", Value::make_str(protos[pr]));
    r.set_top("params", Value::make_object());
    static const char *dips[] = {"0-0-0-0", "1-1-1-1", "0-1-0-1", "1-0-0-2"};
    static const char *ubtn[] = {"HI", "MED", "LOW", "OFF", "LIGHT", "hi"};
    static const char *tbtn[] = {"POWER", "LIGHT", "REVERSE", "SPEED1", "SPEED6", "SPEED7"};
    static const char *cmds[] = {"my", "stop", "up", "my+up", "down", "my+down", "up+down", "prog", "sun+flag", "flag", "x"};
    static const char *hexs[] = {"0x0", "0xFFFF", "0x10000", "0xabcdef", "0xFFFFFF", "0x1000000", "0x12G"};
    const int64_t rep = (int64_t) rnd_below(70) - 3, ctr = (int64_t) rnd_below(70000) - 2;
    if (pr == 0) {
      r.set_param("dip", Value::make_str(dips[rnd_below(4)]));
      r.set_param("button", Value::make_str(ubtn[rnd_below(6)]));
    } else if (pr == 1) {
      r.set_param("remote_id", Value::make_str(hexs[rnd_below(4)]));
      r.set_param("button", Value::make_str(tbtn[rnd_below(6)]));
    } else {
      r.set_param("address", Value::make_str(hexs[rnd_below(7)]));
      r.set_param("counter", Value::make_int(ctr));
      r.set_param("command", Value::make_str(cmds[rnd_below(11)]));
      if (rnd_below(2)) r.set_param("key", Value::make_int((int64_t) rnd_below(300) - 2));
    }
    if (rnd_below(2)) r.set_param("repeats", Value::make_int(rep));
    TxParams p;
    if (validate(r, &p) == Err::ok) {
      accepted++;
      pulse_t fb[kMaxFramePulses];
      size_t n = 0, frames = 0;
      TxSequence s;
      s.begin(p);
      while (s.next_frame(fb, kMaxFramePulses, &n)) {
        frames++;
        Decoded d;
        CHECK(decode_any(fb, n, &d) && d.proto == p.proto, "near-valid request does not round-trip");
      }
      CHECK(frames == s.frames_total() && frames > 0, "frame count");
    }
  }
  printf("  fuzz requests: %u iterations, %u accepted\n", 2 * iters, accepted);
  CHECK(accepted > iters / 10, "too few accepted requests: %u", accepted);
}

// (f) static sizes
#define SIZE_LINE(T) printf("  sizeof(%-18s) = %3zu bytes\n", #T, sizeof(T))
static void report_sizes() {
  SIZE_LINE(Uc7216tEncoder);
  SIZE_LINE(T213Encoder);
  SIZE_LINE(SomfyEncoder);
  SIZE_LINE(TxSequence);
  SIZE_LINE(TxParams);
  SIZE_LINE(Decoded);
  SIZE_LINE(TxRequest);
  printf("  frame buffer: kMaxFramePulses = %zu x %zu = %zu bytes\n", (size_t) kMaxFramePulses, sizeof(pulse_t),
         (size_t) kMaxFramePulses * sizeof(pulse_t));
  CHECK(sizeof(TxSequence) <= 48, "TxSequence grew: %zu", sizeof(TxSequence));
  CHECK(sizeof(Decoded) <= 40, "Decoded grew: %zu", sizeof(Decoded));
  CHECK(sizeof(TxRequest) <= 320, "TxRequest grew: %zu", sizeof(TxRequest));
}

int main(int argc, char **argv) {
  if (argc > 1) g_fuzz_iters = (unsigned) atoi(argv[1]);
  struct {
    const char *name;
    void (*fn)();
  } tests[] = {{"vectors: encode byte-identical", test_encode},
               {"vectors: invalid requests", test_invalid},
               {"round trip decode(encode(x))", test_roundtrip},
               {"jitter +-15%", [] { test_jitter(15, 3); }},
               {"jitter +-20%", [] { test_jitter(20, 3); }},
               {"fuzz", [] { test_fuzz(g_fuzz_iters); }},
               {"static sizes", report_sizes}};
  for (auto &t : tests) {
    const unsigned before = g_fail;
    printf("[ RUN  ] %s\n", t.name);
    t.fn();
    printf("[ %s ] %s\n", g_fail == before ? " OK " : "FAIL", t.name);
  }
  printf("\n%u vectors, %u invalid cases, %u checks, %u failures\n", vec::kNumVectors, vec::kNumInvalid, g_checks, g_fail);
  return g_fail ? 1 : 0;
}
