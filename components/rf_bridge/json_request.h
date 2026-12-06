// SPDX-License-Identifier: GPL-3.0-or-later
// ArduinoJson -> rfb::TxRequest / rfb::ConfigRequest mapping (header only; needs only ArduinoJson, so it is also
// compiled by the host tests). Strings in the results point into the document: keep it alive while they are used.
#pragma once
#include <ArduinoJson.h>
#include <string.h>

#include "bridge_core.h"

namespace rfb {

inline Value json_to_value(JsonVariantConst v) {
  if (v.is<const char *>()) return Value::make_str(v.as<const char *>());
  if (v.is<int64_t>()) return Value::make_int(v.as<int64_t>());  // booleans and floats are not integers here
  return Value::make_other();
}

// id to echo in a result: only a string of 1..64 bytes (anything else cannot be a valid request id).
inline const char *json_echo_id(JsonVariantConst root) {
  if (!root.is<JsonObjectConst>()) return nullptr;
  JsonVariantConst v = root["id"];
  if (!v.is<const char *>()) return nullptr;
  const char *s = v.as<const char *>();
  const size_t n = s ? strlen(s) : 0;
  return (n >= 1 && n <= kMaxIdLen) ? s : nullptr;
}

inline void json_fill_tx_request(JsonVariantConst root, TxRequest *req) {
  req->root_is_object = root.is<JsonObjectConst>();
  if (!req->root_is_object) return;
  for (JsonPairConst kv : root.as<JsonObjectConst>()) {
    const char *key = kv.key().c_str();
    if (strcmp(key, "params") == 0) {
      if (kv.value().is<JsonObjectConst>()) {
        req->set_top("params", Value::make_object());
        for (JsonPairConst p : kv.value().as<JsonObjectConst>()) req->set_param(p.key().c_str(), json_to_value(p.value()));
      } else {
        req->set_top("params", Value::make_other());
      }
    } else {
      req->set_top(key, json_to_value(kv.value()));
    }
  }
}

inline void json_fill_config_request(JsonVariantConst root, ConfigRequest *req) {
  req->root_is_object = root.is<JsonObjectConst>();
  if (!req->root_is_object) return;
  for (JsonPairConst kv : root.as<JsonObjectConst>()) {
    const char *key = kv.key().c_str();
    JsonVariantConst v = kv.value();
    if (strcmp(key, "id") == 0) {
      req->has_id = true;
      if (v.is<const char *>()) req->id = v.as<const char *>();
    } else if (strcmp(key, "rx") == 0) {
      req->has_rx = true;
      req->rx_is_bool = v.is<bool>();
      req->rx = v.as<bool>();
    } else if (strcmp(key, "freq_mhz") == 0) {
      req->has_freq = true;
      req->freq_is_num = v.is<double>();
      req->freq = v.as<double>();
    } else if (strcmp(key, "power_dbm") == 0) {
      req->has_power = true;
      req->power_is_num = v.is<double>();
      req->power = v.as<double>();
    } else {
      req->unknown_field = true;
    }
  }
}

}  // namespace rfb
