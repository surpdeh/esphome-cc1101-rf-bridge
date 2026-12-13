// SPDX-License-Identifier: GPL-3.0-or-later
// Host tests for components/rf_bridge/bridge_core (queue, sequencer, debounce, config validation, JSON builders).
// `core_tests --emit` prints "kind<TAB>hex(expected id)<TAB>json" lines; check_json.py parses them with python3.
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "bridge_core.h"

using namespace rfb;

static unsigned g_checks = 0, g_fail = 0;
#define CHECK(cond, ...)                                       \
  do {                                                         \
    g_checks++;                                                \
    if (!(cond)) {                                             \
      if (++g_fail <= 40) {                                    \
        printf("FAIL %s:%d: %s: ", __FILE__, __LINE__, #cond); \
        printf(__VA_ARGS__);                                   \
        printf("\n");                                          \
      }                                                        \
    }                                                          \
  } while (0)
#define CHECK_STR(got, want) CHECK(strcmp((got), (want)) == 0, "got [%s] want [%s]", (got), (want))

static bool g_emit = false;
static void emit(const char *kind, const char *id, const char *json) {
  if (!g_emit) return;
  printf("%s\t", kind);
  for (const char *p = id ? id : ""; *p; p++) printf("%02x", (unsigned char) *p);
  printf("\t%s\n", json);
}

// ---- helpers ---------------------------------------------------------------------------------------------------
static TxParams uc(unsigned repeats) {  // 1 + 3 release frames... repeats button frames
  TxRequest r;
  r.root_is_object = true;
  r.set_top("id", Value::make_str("x"));
  r.set_top("proto", Value::make_str("lucci_uc7216t"));
  r.set_top("params", Value::make_object());
  r.set_param("dip", Value::make_str("1-0-0-1"));
  r.set_param("button", Value::make_str("HI"));
  r.set_param("repeats", Value::make_int(repeats));
  TxParams p;
  Err e = validate(r, &p);
  CHECK(e == Err::ok, "uc validate");
  return p;
}
static TxParams t213(unsigned repeats) {
  TxRequest r;
  r.root_is_object = true;
  r.set_top("id", Value::make_str("x"));
  r.set_top("proto", Value::make_str("lucci_213280"));
  r.set_top("params", Value::make_object());
  r.set_param("remote_id", Value::make_str("0x46F3"));
  r.set_param("button", Value::make_str("SPEED3"));
  r.set_param("repeats", Value::make_int(repeats));
  TxParams p;
  CHECK(validate(r, &p) == Err::ok, "213 validate");
  return p;
}
static TxParams rts(unsigned repeats) {
  TxRequest r;
  r.root_is_object = true;
  r.set_top("id", Value::make_str("x"));
  r.set_top("proto", Value::make_str("somfy_rts"));
  r.set_top("params", Value::make_object());
  r.set_param("address", Value::make_str("0xABCDEF"));
  r.set_param("counter", Value::make_int(1234));
  r.set_param("command", Value::make_str("up"));
  r.set_param("repeats", Value::make_int(repeats));
  TxParams p;
  CHECK(validate(r, &p) == Err::ok, "rts validate");
  return p;
}

// ---- queue / state machine ---------------------------------------------------------------------------------------
static void test_queue_busy() {
  BridgeCore c;
  c.set_capacity(2);
  CHECK(c.enqueue("a", uc(1)) == ResErr::ok, "a");
  CHECK(c.enqueue("b", uc(1)) == ResErr::ok, "b");
  CHECK(c.enqueue("c", uc(1)) == ResErr::busy, "c should be busy");
  CHECK(c.pending() == 2, "pending %u", c.pending());
  // active request still counts
  pulse_t buf[kMaxFramePulses];
  size_t n;
  CHECK(c.tick(0, buf, kMaxFramePulses, &n), "tick");
  CHECK(c.enqueue("c", uc(1)) == ResErr::busy, "active counts toward capacity");
  // drain the first request (4 frames)
  TxResult r;
  bool done = c.frame_sent(10, &r);
  CHECK(!done, "first of 4 frames");
  for (int i = 0; i < 3; i++) {
    CHECK(c.tick(10 + i, buf, kMaxFramePulses, &n), "tick %d", i);
    done = c.frame_sent(20 + i, &r);
  }
  CHECK(done, "request a complete");
  CHECK_STR(r.id, "a");
  CHECK(c.enqueue("c", uc(1)) == ResErr::ok, "slot free again");
  CHECK(c.enqueue("d", uc(1)) == ResErr::busy, "full again");
  // capacity limits
  c.set_capacity(0);
  CHECK(c.capacity() == 1, "min capacity 1");
  c.set_capacity(200);
  CHECK(c.capacity() == kMaxQueue, "max capacity");
}

static void test_order_and_one_frame_per_tick() {
  BridgeCore c;
  c.set_capacity(4);
  const char *ids[3] = {"first", "second", "third"};
  TxParams ps[3] = {uc(2), t213(3), rts(1)};  // 5, 3, 2 frames
  const unsigned frames[3] = {5, 3, 2};
  for (int i = 0; i < 3; i++) CHECK(c.enqueue(ids[i], ps[i]) == ResErr::ok, "enqueue %d", i);
  pulse_t buf[kMaxFramePulses], all[3000], ref[3000];
  size_t bounds[16], n, total;
  uint32_t now = 1000;
  int done_count = 0;
  for (int req = 0; req < 3; req++) {
    size_t refn = encode_all(ps[req], ref, 3000, bounds, 16);
    CHECK(refn > 0, "encode_all");
    unsigned got = 0;
    total = 0;
    for (;;) {
      CHECK(c.tick(now, buf, kMaxFramePulses, &n), "tick req %d frame %u", req, got);
      // a second tick before frame_sent produces nothing (one frame per tick)
      pulse_t buf2[kMaxFramePulses];
      size_t n2 = 99;
      CHECK(!c.tick(now, buf2, kMaxFramePulses, &n2), "no second frame without frame_sent");
      memcpy(all + total, buf, n * sizeof(pulse_t));
      total += n;
      got++;
      now += 30;
      TxResult r;
      if (c.frame_sent(now, &r)) {
        CHECK_STR(r.id, ids[req]);
        CHECK(r.ok, "ok");
        CHECK(r.frames == frames[req], "frames %u want %u", r.frames, frames[req]);
        CHECK(r.ms == 30u * frames[req], "ms %u want %u", (unsigned) r.ms, 30u * frames[req]);
        done_count++;
        break;
      }
    }
    CHECK(got == frames[req], "ticks %u want %u", got, frames[req]);
    CHECK(total == refn && memcmp(all, ref, total * sizeof(pulse_t)) == 0, "pulses equal encode_all for req %d", req);
    now += 5;  // idle time between requests does not count
  }
  CHECK(done_count == 3, "three results");
  CHECK(!c.has_work(), "drained");
  CHECK(!c.tick(now, buf, kMaxFramePulses, &n), "nothing to do");
  TxResult r;
  CHECK(!c.frame_sent(now, &r), "frame_sent without frame");
}

static void test_tick_guards() {
  BridgeCore c;
  CHECK(c.enqueue("g", rts(0)) == ResErr::ok, "enqueue");
  pulse_t small[kMaxFramePulses - 1];
  size_t n;
  CHECK(!c.tick(0, small, kMaxFramePulses - 1, &n), "buffer too small");
  CHECK(c.pending() == 1 && !c.active(), "request untouched");
  pulse_t buf[kMaxFramePulses];
  CHECK(c.tick(500, buf, kMaxFramePulses, &n) && n > 10, "tick");
  CHECK(c.active(), "active");
  TxResult r;
  CHECK(c.frame_sent(512, &r), "single-frame sequence done");
  CHECK(r.frames == 1 && r.ms == 12, "frames %u ms %u", r.frames, (unsigned) r.ms);
  CHECK(c.last_activity_ms() == 512 && c.ever_active(), "activity");
  // millis wrap-around does not break the elapsed time
  CHECK(c.enqueue("w", rts(0)) == ResErr::ok, "enqueue w");
  CHECK(c.tick(0xFFFFFFF0u, buf, kMaxFramePulses, &n), "tick wrap");
  CHECK(c.frame_sent(0x10u, &r) && r.ms == 0x20, "wrap ms %u", (unsigned) r.ms);
  // 64-char id kept whole
  char id64[65];
  memset(id64, 'k', 64);
  id64[64] = 0;
  CHECK(c.enqueue(id64, rts(0)) == ResErr::ok, "id64");
  CHECK(c.tick(0, buf, kMaxFramePulses, &n) && c.frame_sent(1, &r) && strcmp(r.id, id64) == 0, "id64 echoed");
}

// ---- JSON builders -----------------------------------------------------------------------------------------------
static void test_json() {
  char b[512];
  size_t n;
  n = build_tx_result(b, sizeof b, "a1", true, ResErr::ok, 3, 420);
  CHECK_STR(b, "{\"id\":\"a1\",\"ok\":true,\"frames\":3,\"ms\":420}");
  CHECK(n == strlen(b), "len");
  emit("tx_ok", "a1", b);
  build_tx_result(b, sizeof b, "a2", false, ResErr::busy, 0, 0);
  CHECK_STR(b, "{\"id\":\"a2\",\"ok\":false,\"error\":\"busy\"}");
  emit("tx_err", "a2", b);
  build_tx_result(b, sizeof b, nullptr, false, ResErr::bad_params, 0, 0);
  CHECK_STR(b, "{\"ok\":false,\"error\":\"bad_params\"}");
  emit("tx_err_noid", "", b);
  const ResErr all[] = {ResErr::bad_params, ResErr::unknown_protocol, ResErr::unknown_button, ResErr::out_of_range,
                        ResErr::busy,       ResErr::too_large,        ResErr::unsupported};
  for (ResErr e : all) {
    build_tx_result(b, sizeof b, "e", false, e, 0, 0);
    emit("tx_err", "e", b);
  }

  // escaping of ids
  const char *ids[] = {"plain-id_0.9",
                       "quote\"inside",
                       "back\\slash",
                       "both\\\"x",
                       "tab\there\nnewline\rcr",
                       "ctrl\x01\x02\x1f",
                       "del\x7f",
                       "caf\xc3\xa9 \xe2\x82\xac \xf0\x9f\x98\x80",
                       "\"",
                       "\\",
                       "{\"ok\":true}",
                       "</script>"};
  for (const char *id : ids) {
    n = build_tx_result(b, sizeof b, id, true, ResErr::ok, 1, 2);
    CHECK(n > 0, "builds for id");
    emit("tx_ok", id, b);
  }
  n = build_tx_result(b, sizeof b, "q\"b\\c\n", true, ResErr::ok, 1, 2);
  CHECK_STR(b, "{\"id\":\"q\\\"b\\\\c\\u000a\",\"ok\":true,\"frames\":1,\"ms\":2}");
  // invalid UTF-8 becomes U+FFFD (still valid JSON)
  n = build_tx_result(b, sizeof b, "bad\xff\xc3(\xe2\x82", true, ResErr::ok, 1, 2);
  CHECK(n > 0 && strstr(b, "\\ufffd") != nullptr, "invalid utf8 replaced: %s", b);
  emit("tx_ok_badutf8", "", b);  // id not compared (expected id empty -> check_json skips when hex is empty)
  // longest id (64 bytes of escape-heavy chars) still fits the result buffer used by the component
  char id64[65];
  memset(id64, '"', 64);
  id64[64] = 0;
  char b256[kResultBufSize];
  n = build_tx_result(b256, sizeof b256, id64, true, ResErr::ok, 65535, 4294967295u);
  CHECK(n > 0, "64 escaped quotes fit: need %zu", n);
  emit("tx_ok", id64, b256);
  memset(id64, 0x01, 64);  // worst case: every byte becomes a 6-char escape
  n = build_tx_result(b256, sizeof b256, id64, true, ResErr::ok, 65535, 4294967295u);
  CHECK(n > 0 && n < kResultBufSize, "64 control chars fit: n=%zu", n);
  emit("tx_ok", id64, b256);
  // overflow reported, buffer terminated
  char tiny[8];
  CHECK(build_tx_result(tiny, sizeof tiny, "abcdef", true, ResErr::ok, 1, 1) == 0, "overflow returns 0");
  CHECK(build_tx_result(tiny, 0, "a", true, ResErr::ok, 1, 1) == 0, "cap 0");

  // info
  InfoData i;
  i.version = "0.1.0";
  i.has_freq = true;
  i.freq.set_all(433.92f);
  i.freq.mhz[2] = 433.42f;
  i.has_power = true;
  i.power_dbm = -20;
  i.has_rx = true;
  i.rx_enabled = true;
  build_info(b, sizeof b, i);
  CHECK_STR(b,
            "{\"version\":\"0.1.0\",\"protocols\":[\"lucci_uc7216t\",\"lucci_213280\",\"somfy_rts\"],\"freq_mhz\":{\"lucci_uc7216t\":433.92,"
            "\"lucci_213280\":433.92,\"somfy_rts\":433.42},\"rx_freq_mhz\":433.92,\"power_dbm\":-20,\"rx\":true}");
  emit("info", "", b);
  InfoData i2;
  i2.version = "x\"y";
  build_info(b, sizeof b, i2);
  CHECK_STR(b, "{\"version\":\"x\\\"y\",\"protocols\":[\"lucci_uc7216t\",\"lucci_213280\",\"somfy_rts\"]}");
  emit("info", "", b);
  i.freq.set_all(433.42f);
  i.power_dbm = -7.5f;
  build_info(b, sizeof b, i);
  CHECK(strstr(b, "\"somfy_rts\":433.42},\"rx_freq_mhz\":433.42,") && strstr(b, "\"power_dbm\":-7.5,"), "num3: %s", b);
  emit("info", "", b);

  // config result
  build_config_result(b, sizeof b, "c1", ResErr::ok, &i);
  CHECK_STR(b, "{\"id\":\"c1\",\"ok\":true,\"freq_mhz\":{\"lucci_uc7216t\":433.42,\"lucci_213280\":433.42,"
            "\"somfy_rts\":433.42},\"rx_freq_mhz\":433.42,\"power_dbm\":-7.5,\"rx\":true}");
  emit("cfg", "c1", b);
  build_config_result(b, sizeof b, nullptr, ResErr::unsupported, nullptr);
  CHECK_STR(b, "{\"ok\":false,\"error\":\"unsupported\"}");
  emit("cfg", "", b);

  // log_safe: ids from the network must not forge log lines or terminal escapes
  {
    char o[16];
    size_t k = log_safe(o, sizeof o, "a\r\nb\x1b[2J\x7f\xc3\xa9z");
    CHECK(k == 12 && strcmp(o, "a??b?[2J???z") == 0, "log_safe replaces control and non-ASCII bytes: [%s]", o);
    k = log_safe(o, 4, "abcdef");
    CHECK(k == 3 && strcmp(o, "abc") == 0, "log_safe truncates to cap-1");
    CHECK(log_safe(o, sizeof o, nullptr) == 0 && o[0] == 0, "log_safe(nullptr)");
    CHECK(log_safe(o, 0, "x") == 0, "log_safe cap 0");
  }
  // json_escape directly
  n = json_escape(b, sizeof b, "a\"b");
  CHECK(n == 6 && strcmp(b, "\"a\\\"b\"") == 0, "json_escape");
}

static void test_rx_json() {
  char b[512];
  Decoded d;
  pulse_t buf[3000];
  size_t n;
  // round trip through the real decoders so the rx text matches what the library produces
  TxParams p = uc(1);
  n = encode_all(p, buf, 3000, nullptr, 0);
  CHECK(n > 0, "encode");
  bool ok = decode_any(buf, 26, &d);
  CHECK(ok && !rx_drop_reason(d), "uc decode/publishable");
  CHECK(build_rx(b, sizeof b, d, 123456789, true, -62) > 0, "build_rx uc");
  CHECK_STR(b, "{\"proto\":\"lucci_uc7216t\",\"params\":{\"dip\":\"1-0-0-1\",\"button\":\"HI\"},\"rssi\":-62,\"ts_ms\":123456789}");
  emit("rx", "", b);
  p = t213(1);
  n = encode_all(p, buf, 3000, nullptr, 0);
  ok = decode_any(buf, n, &d);
  CHECK(ok && !rx_drop_reason(d), "213 decode");
  build_rx(b, sizeof b, d, 5, false, 0);
  CHECK_STR(b, "{\"proto\":\"lucci_213280\",\"params\":{\"remote_id\":\"0x46F3\",\"button\":\"SPEED3\"},\"ts_ms\":5}");
  emit("rx", "", b);
  p = rts(0);
  n = encode_all(p, buf, 3000, nullptr, 0);
  ok = decode_any(buf, n, &d);
  CHECK(ok && !rx_drop_reason(d), "rts decode");
  build_rx(b, sizeof b, d, 4294967295u, false, 0);
  CHECK(strstr(b, "\"proto\":\"somfy_rts\"") && strstr(b, "\"address\":\"0xABCDEF\"") && strstr(b, "\"counter\":1234") &&
            strstr(b, "\"command\":\"up\"") && strstr(b, "\"ts_ms\":4294967295"),
        "rts rx: %s", b);
  emit("rx", "", b);

  // drop reasons
  Decoded t = d;
  t.checksum_ok = false;
  CHECK(rx_drop_reason(t) != nullptr, "checksum drop");
  t = d;
  t.truncated = true;
  CHECK(rx_drop_reason(t) != nullptr, "truncated drop");
  t = d;
  t.name = nullptr;
  CHECK(rx_drop_reason(t) != nullptr, "unknown code drop");
  t = Decoded();
  CHECK(rx_drop_reason(t) != nullptr, "no proto drop");
  t.proto = Protocol::lucci_uc7216t;
  t.name = "release";
  t.code = 0;
  CHECK(rx_drop_reason(t) != nullptr, "release drop");
  // a real 12-bit release frame from the encoder: frames 2..4 of uc(1)
  size_t bounds[8];
  p = uc(1);
  n = encode_all(p, buf, 3000, bounds, 8);
  Decoded rel;
  CHECK(decode_any(buf + bounds[1], bounds[2] - bounds[1], &rel) && rx_drop_reason(rel), "release frame dropped");
}

// ---- gate sensor (receive only; synthetic ids, never a real unit's) ---------------------------------------------------
// One frame as the receiver reports it: 24 bit pairs, then the sync pulse and the long gap. `scale` (percent) skews
// every pulse, `flags`: 1 = no trailing gap, 2 = no sync and no gap, 4 = leading gap.
static size_t gate_frame(pulse_t *o, uint32_t value, unsigned t, unsigned scale, unsigned flags) {
  size_t n = 0;
  auto add = [&](int sign, unsigned us) { o[n++] = sign * (pulse_t) (us * scale / 100); };
  if (flags & 4) add(-1, 20000);
  for (int b = 23; b >= 0; b--) {
    const bool one = (value >> b) & 1u;
    add(+1, one ? 3 * t : t);
    add(-1, one ? t : 3 * t);
  }
  if (!(flags & 2)) {
    add(+1, t);
    if (!(flags & 1)) add(-1, 31 * t);
  }
  return n;
}

static void test_gate() {
  pulse_t buf[64];
  Decoded d;
  char b[256];
  const unsigned ts[] = {479, 490, 497};
  const uint32_t ids[] = {0xF00D1, 0x12345, 0x00001, 0xFFFFF};
  for (unsigned t : ts)
    for (uint32_t id : ids)
      for (unsigned si = 0; si < 3; si++)
        for (unsigned fi = 0; fi < 5; fi++) {
          const unsigned scale = 100 + 20 * (si == 1) - 20 * (si == 2);  // 100, 120, 80
          const unsigned flags = fi == 4 ? 5u : (fi == 3 ? 4u : fi);  // 0 1 2 4 5
          const size_t n = gate_frame(buf, (id << 4) | 0x8, t, scale, flags);
          const bool ok = decode_any(buf, n, &d);
          CHECK(ok && d.proto == Protocol::gate_opening && d.address == id && d.code == 8 && d.nbits == 24 &&
                    d.name && strcmp(d.name, "opened") == 0 && !rx_drop_reason(d),
                "gate t=%u id=%05X scale=%u flags=%u", t, (unsigned) id, scale, flags);
        }
  // json
  size_t n = gate_frame(buf, (0xF00D1u << 4) | 0x8, 490, 100, 0);
  CHECK(decode_any(buf, n, &d), "gate decode");
  build_rx(b, sizeof b, d, 77, false, 0);
  CHECK_STR(b, "{\"proto\":\"gate_opening\",\"params\":{\"id\":\"0xF00D1\",\"data\":8},\"ts_ms\":77}");
  emit("rx", "", b);
  // another data nibble is decoded but dropped (unknown code)
  n = gate_frame(buf, (0xF00D1u << 4) | 0x4, 490, 100, 0);
  CHECK(decode_any(buf, n, &d) && d.proto == Protocol::gate_opening && d.code == 4 && rx_drop_reason(d), "data 4 dropped");
  // different ids give different fingerprints
  Decoded d2;
  n = gate_frame(buf, (0x12345u << 4) | 0x8, 490, 100, 0);
  CHECK(decode_any(buf, n, &d2) && rx_fingerprint(d) != rx_fingerprint(d2), "fingerprint per id");
  // negatives: 23 and 25 bits, a bad pulse, a stray pulse before the end
  n = gate_frame(buf, 0xF00D18, 490, 100, 0);
  CHECK(!gate_decode(buf + 2, n - 2, &d), "23 bits rejected");
  pulse_t big[80];
  size_t m = gate_frame(big, 0xF00D18, 490, 100, 2);
  big[m++] = 490;
  big[m++] = -1470;
  CHECK(!gate_decode(big, m, &d), "25 bits rejected");
  n = gate_frame(buf, 0xF00D18, 490, 100, 0);
  buf[10] = 2300;
  CHECK(!gate_decode(buf, n, &d), "bad pulse rejected");
  n = gate_frame(buf, 0xF00D18, 490, 100, 0);
  buf[n - 2] = 4000;  // sync pulse far too long
  CHECK(!gate_decode(buf, n, &d), "bad sync rejected");
  // Lucci frames are not gate frames, and gate frames are not Lucci frames
  TxParams p = t213(1);
  n = encode_all(p, buf, 64, nullptr, 0);
  CHECK(n > 0 && !gate_decode(buf, n, &d), "213280 is not a gate frame");
  p = uc(1);
  pulse_t ucbuf[200];
  n = encode_all(p, ucbuf, 200, nullptr, 0);
  CHECK(n >= 26 && !gate_decode(ucbuf, 26, &d), "uc7216t is not a gate frame");
  n = gate_frame(buf, (0xF00D1u << 4) | 0x8, 490, 100, 0);
  CHECK(!t213_decode(buf, n, &d) || d.proto == Protocol::lucci_213280, "t213 may see it, decode_any must not");
  CHECK(decode_any(buf, n, &d) && d.proto == Protocol::gate_opening, "decode_any prefers gate");
  // receive only: never accepted as a transmit protocol
  CHECK(protocol_from_name("gate_opening") == Protocol::none, "gate_opening is not a tx protocol");
  CHECK_STR(protocol_name(Protocol::gate_opening), "gate_opening");
  // noise
  for (size_t i = 0; i < 20; i++) buf[i] = (i & 1) ? -300 : 300;
  CHECK(!gate_decode(buf, 20, &d) && !gate_decode(buf, 0, &d), "noise/empty");
}

static void test_debounce() {
  RxDebounce db;
  db.set_interval(500);
  CHECK(db.accept(1, 1000), "first");
  CHECK(!db.accept(1, 1100), "dup within interval");
  CHECK(!db.accept(1, 1590), "dup refreshed by the previous sighting (held button)");
  CHECK(!db.accept(1, 2080), "still held");
  CHECK(db.accept(1, 2580), "after silence >= interval");
  CHECK(db.accept(2, 2600), "different frame passes");
  CHECK(!db.accept(1, 2650), "interleaved remotes tracked separately");
  CHECK(!db.accept(2, 2700), "second dup");
  // more distinct frames than entries: oldest evicted, never crashes
  for (uint32_t k = 10; k < 20; k++) CHECK(db.accept(k, 3000 + k), "distinct %u", (unsigned) k);
  CHECK(db.accept(10, 3100), "evicted entry accepted again");
  // interval 0 disables debouncing
  db.set_interval(0);
  CHECK(db.accept(77, 5000) && db.accept(77, 5000), "interval 0");
  // wrap-around
  db.set_interval(500);
  CHECK(db.accept(5, 0xFFFFFF00u), "wrap first");
  CHECK(!db.accept(5, 0x10u), "wrap dup (272 ms)");
  CHECK(db.accept(5, 0x400u), "wrap after");
  // fingerprints differ for different frames and agree for equal ones
  Decoded a, b2;
  a.proto = b2.proto = Protocol::somfy_rts;
  a.counter = 5;
  b2.counter = 6;
  CHECK(rx_fingerprint(a) != rx_fingerprint(b2), "fp differs");
  b2.counter = 5;
  CHECK(rx_fingerprint(a) == rx_fingerprint(b2), "fp equal");
}

static void test_config() {
  ConfigRequest r;
  ConfigParams p;
  CHECK(validate_config(r, true, &p) == ResErr::bad_params, "not object");
  r.root_is_object = true;
  CHECK(validate_config(r, true, &p) == ResErr::bad_params, "empty object");
  r.has_rx = true;
  CHECK(validate_config(r, true, &p) == ResErr::bad_params, "rx not bool");
  r.rx_is_bool = true;
  r.rx = false;
  CHECK(validate_config(r, false, &p) == ResErr::ok && p.set_rx && !p.rx && !p.set_freq, "rx ok without radio");
  r.has_freq = true;
  r.freq_is_num = true;
  r.freq = 433.42;
  CHECK(validate_config(r, false, &p) == ResErr::unsupported, "freq unsupported without radio");
  CHECK(validate_config(r, true, &p) == ResErr::ok && p.set_freq && p.freq_mhz > 433.4f && p.freq_mhz < 433.5f, "freq ok");
  r.freq = 350;
  CHECK(validate_config(r, true, &p) == ResErr::out_of_range, "freq gap band");
  r.freq = 868.3;
  CHECK(validate_config(r, true, &p) == ResErr::ok, "868");
  r.freq = 1000;
  CHECK(validate_config(r, true, &p) == ResErr::out_of_range, "freq high");
  r.freq = 0.0 / 0.0 * 0 + __builtin_nan("");
  CHECK(validate_config(r, true, &p) == ResErr::out_of_range, "nan");
  r.freq = 433.92;
  r.has_power = true;
  r.power_is_num = true;
  r.power = 12;
  CHECK(validate_config(r, true, &p) == ResErr::out_of_range, "power high");
  r.power = -31;
  CHECK(validate_config(r, true, &p) == ResErr::out_of_range, "power low");
  r.power = -10;
  CHECK(validate_config(r, true, &p) == ResErr::ok && p.set_power && p.power_dbm == -10.0f, "power ok");
  r.has_id = true;
  CHECK(validate_config(r, true, &p) == ResErr::bad_params, "id not string");
  r.id = "";
  CHECK(validate_config(r, true, &p) == ResErr::bad_params, "empty id");
  char long_id[70];
  memset(long_id, 'a', 69);
  long_id[69] = 0;
  r.id = long_id;
  CHECK(validate_config(r, true, &p) == ResErr::bad_params, "id too long");
  r.id = "ok-id";
  CHECK(validate_config(r, true, &p) == ResErr::ok, "id ok");
  r.unknown_field = true;
  CHECK(validate_config(r, true, &p) == ResErr::bad_params, "unknown field");
}

static void report_sizes() {
  fprintf(g_emit ? stderr : stdout, "  sizeof(BridgeCore) = %zu, TxResult = %zu, RxDebounce = %zu, ConfigRequest = %zu\n", sizeof(BridgeCore),
         sizeof(TxResult), sizeof(RxDebounce), sizeof(ConfigRequest));
  CHECK(sizeof(BridgeCore) < 1000, "BridgeCore grew: %zu", sizeof(BridgeCore));
}

// ---- frequency per protocol ------------------------------------------------------------------------------------
// Mirrors RFBridge::send_one_frame_(): retune once before the first frame of a request, and back to the receive
// frequency only when the queue has run empty.
static unsigned run_sim(BridgeCore &c, const FreqPlan &plan, FreqTracker &tr, bool rx_on, float seen[16]) {
  unsigned retunes = 0;
  pulse_t buf[kMaxFramePulses];
  size_t n;
  uint32_t now = 0;
  for (unsigned guard = 0; c.has_work() && guard < 1000; guard++) {
    Protocol next = c.next_protocol();
    if (next != Protocol::none && tr.retune_to(plan.for_protocol(next))) seen[retunes++] = tr.current();
    if (!c.tick(now, buf, kMaxFramePulses, &n)) break;
    TxResult r;
    now += 30;
    if (c.frame_sent(now, &r) && !c.has_work() && rx_on && tr.retune_to(plan.rx)) seen[retunes++] = tr.current();
  }
  return retunes;
}

static void test_freq() {
  FreqPlan plan;
  CHECK(plan.for_protocol(Protocol::somfy_rts) > 433.41f && plan.for_protocol(Protocol::somfy_rts) < 433.43f, "rts default");
  CHECK(plan.for_protocol(Protocol::lucci_213280) > 433.97f && plan.for_protocol(Protocol::lucci_213280) < 433.99f, "lucci default");
  CHECK(plan.for_protocol(Protocol::none) == plan.rx, "none -> rx");
  CHECK(!freq_differs(433.42f, 433.4204f) && freq_differs(433.42f, 433.43f), "freq_differs 1 kHz");
  plan.set_all(433.92f);
  CHECK(plan.mhz[0] == 433.92f && plan.mhz[2] == 433.92f && plan.rx == 433.92f, "set_all");
  plan = FreqPlan();

  {  // the glue publishes info into a 320-byte buffer: the largest realistic info must fit
    InfoData i;
    i.version = "0.1.0";
    i.has_freq = i.has_power = i.has_rx = i.rx_enabled = true;
    i.freq.mhz[0] = i.freq.mhz[1] = i.freq.mhz[2] = i.freq.rx = 928.123f;
    i.power_dbm = -30.5f;
    char b[320];
    size_t n = build_info(b, sizeof b, i);
    CHECK(n > 0 && n < 280, "info size %zu", n);
  }

  float seen[16];
  // uc, uc, rts, rx on: no retune for the Lucci pair (radio starts on rx = Lucci), one to RTS, one back
  {
    BridgeCore c;
    FreqTracker tr;
    tr.set_current(plan.rx);
    CHECK(c.next_protocol() == Protocol::none, "empty queue");
    c.enqueue("a", uc(1));
    c.enqueue("b", uc(1));
    c.enqueue("c", rts(0));
    CHECK(c.next_protocol() == Protocol::lucci_uc7216t, "next is uc");
    unsigned n = run_sim(c, plan, tr, true, seen);
    CHECK(n == 1 + 1 && seen[0] == plan.mhz[2] && seen[1] == plan.rx, "uc,uc,rts: %u retunes", n);
  }
  // rts, rts, 213: one to RTS, one to Lucci, nothing back (rx = Lucci already there)
  {
    BridgeCore c;
    FreqTracker tr;
    tr.set_current(plan.rx);
    c.enqueue("a", rts(0));
    c.enqueue("b", rts(0));
    c.enqueue("c", t213(1));
    unsigned n = run_sim(c, plan, tr, true, seen);
    CHECK(n == 2 && seen[0] == plan.mhz[2] && seen[1] == plan.mhz[1], "rts,rts,213: %u retunes", n);
  }
  // without a receiver the radio stays on the last transmit frequency
  {
    BridgeCore c;
    FreqTracker tr;
    tr.set_current(plan.rx);
    c.enqueue("a", rts(0));
    unsigned n = run_sim(c, plan, tr, false, seen);
    CHECK(n == 1 && tr.current() == plan.mhz[2], "no rx: stays on RTS");
    c.enqueue("b", rts(0));
    CHECK(run_sim(c, plan, tr, false, seen) == 0, "no second retune");
  }
  // one frequency for everything: never retunes
  {
    BridgeCore c;
    FreqPlan one;
    one.set_all(433.92f);
    FreqTracker tr;
    tr.set_current(433.92f);
    c.enqueue("a", rts(0));
    c.enqueue("b", uc(1));
    CHECK(run_sim(c, one, tr, true, seen) == 0, "single frequency: no retune");
  }
}

int main(int argc, char **argv) {
  g_emit = argc > 1 && strcmp(argv[1], "--emit") == 0;
  struct {
    const char *name;
    void (*fn)();
  } tests[] = {{"queue full -> busy", test_queue_busy},
               {"in-order execution, one frame per tick, timing", test_order_and_one_frame_per_tick},
               {"tick guards, wrap-around, 64-char id", test_tick_guards},
               {"json builders and id escaping", test_json},
               {"rx json and drop reasons", test_rx_json},
               {"gate sensor decode", test_gate},
               {"rx debounce", test_debounce},
               {"config validation", test_config},
               {"frequency per protocol", test_freq},
               {"static sizes", report_sizes}};
  FILE *out = g_emit ? stderr : stdout;  // keep stdout clean for the JSON lines in --emit mode
  for (auto &t : tests) {
    const unsigned before = g_fail;
    t.fn();
    fprintf(out, "[ %s ] %s\n", g_fail == before ? " OK " : "FAIL", t.name);
  }
  fprintf(out, "\n%u core checks, %u failures\n", g_checks, g_fail);
  return g_fail ? 1 : 0;
}
