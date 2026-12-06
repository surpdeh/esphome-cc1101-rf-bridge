// SPDX-License-Identifier: GPL-3.0-or-later
// Host harness for components/rf_bridge/json_request.h (the ArduinoJson -> rfb mapping the ESPHome glue uses).
// stdin: one hex-encoded payload per line. stdout: "<tx|cfg> TAB <result> TAB <hex of echoed id or empty>" per line.
// Driven by check_glue.py with the golden vectors. Built only when ARDUINOJSON_DIR is given (see CMakeLists.txt).
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "json_request.h"

static int hexval(int c) { return c >= '0' && c <= '9' ? c - '0' : (c >= 'a' && c <= 'f' ? c - 'a' + 10 : -1); }

int main() {
  static char line[8192];
  static char payload[4096];
  while (fgets(line, sizeof line, stdin)) {
    size_t n = 0;
    for (size_t i = 0; line[i] && line[i + 1] && hexval(line[i]) >= 0; i += 2) payload[n++] = (char) (hexval(line[i]) * 16 + hexval(line[i + 1]));
    payload[n] = 0;
    for (int mode = 0; mode < 2; mode++) {
      JsonDocument doc;  // like json::parse_json: on a parse error the document is empty, so the root is not an object
      if (deserializeJson(doc, (const uint8_t *) payload, n) != DeserializationError::Ok) doc.clear();
      JsonVariantConst root = doc.as<JsonVariantConst>();
      const char *id = rfb::json_echo_id(root);
      const char *res;
      if (mode == 0) {
        rfb::TxRequest req;
        rfb::TxParams p;
        rfb::json_fill_tx_request(root, &req);
        res = rfb::err_name(rfb::validate(req, &p));
      } else {
        rfb::ConfigRequest req;
        rfb::ConfigParams p;
        rfb::json_fill_config_request(root, &req);
        res = rfb::res_err_name(rfb::validate_config(req, true, &p));
      }
      printf("%s\t%s\t", mode == 0 ? "tx" : "cfg", res);
      for (const char *q = id ? id : ""; *q; q++) printf("%02x", (unsigned char) *q);
      printf("\n");
    }
  }
  return 0;
}
