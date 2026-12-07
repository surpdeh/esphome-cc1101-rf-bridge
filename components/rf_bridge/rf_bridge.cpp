// SPDX-License-Identifier: GPL-3.0-or-later
#include "rf_bridge.h"

#include <string.h>

#include "esphome/components/json/json_util.h"
#include "esphome/components/mqtt/mqtt_client.h"
#include "esphome/core/application.h"
#include "esphome/core/hal.h"
#include "esphome/core/log.h"
#include "json_request.h"
#ifdef RF_BRIDGE_HAS_RADIO
#include "esphome/components/cc1101/cc1101.h"
#endif

namespace esphome {
namespace rf_bridge {

static const char *const TAG = "rf_bridge";
static const char *const VERSION = "0.1.2";
// Radio output right after a transmission (the receiver sees our own signal / the CC1101 switching back to RX).
static const uint32_t RX_QUIET_AFTER_TX_MS = 300;

void RFBridge::setup() {
  if (this->node_ == nullptr) this->node_ = App.get_name().c_str();
  const std::string base = std::string(this->prefix_) + "/" + this->node_;
  this->t_status_ = base + "/status";
  this->t_tx_set_ = base + "/tx/set";
  this->t_tx_result_ = base + "/tx/result";
  this->t_rx_ = base + "/rx";
  this->t_info_ = base + "/info";
  this->t_cfg_set_ = base + "/config/set";
  this->t_cfg_result_ = base + "/config/result";

  // Availability: retained online (birth) / offline (last will) on <base>/status, whatever the YAML says.
  mqtt::MQTTClientComponent *m = mqtt::global_mqtt_client;
  mqtt::MQTTMessage will{this->t_status_, "offline", 1, true};
  mqtt::MQTTMessage birth{this->t_status_, "online", 1, true};
  m->set_last_will(std::move(will));
  m->set_birth_message(std::move(birth));

  m->subscribe(
      this->t_tx_set_,
      [this](const std::string &, const std::string &payload) {
        this->handle_message("tx/set", payload.c_str(), payload.size());
      },
      1);
  m->subscribe(
      this->t_cfg_set_,
      [this](const std::string &, const std::string &payload) {
        this->handle_message("config/set", payload.c_str(), payload.size());
      },
      1);

  // Listen on the receive frequency from the start (the YAML frequency may differ).
  this->retune_(this->plan_.rx);

  // Keep the transmitter's pulse vector at its final size, so no frame ever reallocates it.
  auto call = this->tx_->transmit();
  call.get_data()->reserve(rfb::kMaxFramePulses);
}

void RFBridge::dump_config() {
  ESP_LOGCONFIG(TAG,
                "RF bridge %s:\n"
                "  Topic base: %s/%s\n"
                "  Queue: %u, max payload: %u\n"
                "  RX: %s, radio control: %s",
                VERSION, this->prefix_, this->node_ ? this->node_ : "(app name)", this->core_.capacity(),
                (unsigned) this->max_payload_, this->has_rx_ ? "yes" : "no", this->radio_ ? "yes" : "no");
}

void RFBridge::loop() {
  const bool connected = mqtt::global_mqtt_client->is_connected();
  if (connected && !this->was_connected_) this->publish_info_();
  this->was_connected_ = connected;
  if (this->core_.has_work()) this->send_one_frame_();
}

bool RFBridge::publish_(const std::string &topic, const char *text, size_t len, uint8_t qos, bool retain) {
  if (len == 0) return false;
  if (!mqtt::global_mqtt_client->is_connected()) return false;
  return mqtt::global_mqtt_client->publish(topic.c_str(), text, len, qos, retain);
}

void RFBridge::fill_info_(rfb::InfoData *i) const {
  i->version = VERSION;
  i->has_freq = i->has_power = this->radio_ != nullptr;
  i->freq = this->plan_;
  i->power_dbm = this->power_dbm_;
  i->has_rx = this->has_rx_;
  i->rx_enabled = this->rx_enabled_ && this->has_rx_;
}

void RFBridge::publish_info_() {
  rfb::InfoData i;
  this->fill_info_(&i);
  char buf[320];
  const size_t n = rfb::build_info(buf, sizeof buf, i);
  if (!this->publish_(this->t_info_, buf, n, 1, true)) ESP_LOGW(TAG, "info not published");
}

void RFBridge::publish_tx_result_(const char *id, bool ok, rfb::ResErr err, unsigned frames, uint32_t ms) {
  char buf[rfb::kResultBufSize];
  const size_t n = rfb::build_tx_result(buf, sizeof buf, id, ok, err, frames, ms);
  char safe_id[rfb::kMaxIdLen + 1];  // the id comes from the network: keep control characters out of the serial log
  rfb::log_safe(safe_id, sizeof safe_id, id ? id : "?");
  if (ok)
    ESP_LOGI(TAG, "tx %s: ok, %u frames, %u ms", safe_id, frames, (unsigned) ms);
  else
    ESP_LOGW(TAG, "tx %s: rejected: %s", safe_id, rfb::res_err_name(err));
  if (!this->publish_(this->t_tx_result_, buf, n, 1, false)) ESP_LOGW(TAG, "tx/result not published (MQTT down?)");
}

void RFBridge::handle_message(const char *topic_suffix, const char *payload, size_t len) {
  if (strcmp(topic_suffix, "tx/set") == 0)
    this->handle_tx_(payload, len);
  else if (strcmp(topic_suffix, "config/set") == 0)
    this->handle_config_(payload, len);
  else
    ESP_LOGW(TAG, "ignoring message for unknown topic '%s'", topic_suffix);
}

void RFBridge::handle_tx_(const char *payload, size_t len) {
  if (len > this->max_payload_) {
    this->publish_tx_result_(nullptr, false, rfb::ResErr::too_large, 0, 0);
    return;
  }
  // The document owns every string below; nothing may be kept after this function returns (the core copies the id).
  JsonDocument doc = json::parse_json(reinterpret_cast<const uint8_t *>(payload), len);
  JsonVariantConst root = doc.as<JsonVariantConst>();
  rfb::TxRequest req;
  rfb::json_fill_tx_request(root, &req);
  const char *id = rfb::json_echo_id(root);
  rfb::TxParams params;
  rfb::ResErr err = rfb::res_err_from(rfb::validate(req, &params));
  if (err == rfb::ResErr::ok) err = this->core_.enqueue(id, params);
  if (err != rfb::ResErr::ok) {
    this->publish_tx_result_(id, false, err, 0, 0);
    return;
  }
  char safe_id[rfb::kMaxIdLen + 1];
  rfb::log_safe(safe_id, sizeof safe_id, id);
  ESP_LOGD(TAG, "queued %s: %s (pending %u)", safe_id, rfb::protocol_name(params.proto), this->core_.pending());
}

void RFBridge::handle_config_(const char *payload, size_t len) {
  char buf[rfb::kResultBufSize];
  const char *id = nullptr;
  rfb::ResErr err = rfb::ResErr::too_large;
  rfb::ConfigParams cp;
  if (len <= this->max_payload_) {
    JsonDocument doc = json::parse_json(reinterpret_cast<const uint8_t *>(payload), len);
    JsonVariantConst root = doc.as<JsonVariantConst>();
    rfb::ConfigRequest req;
    rfb::json_fill_config_request(root, &req);
    err = rfb::validate_config(req, this->radio_ != nullptr, &cp);
    id = rfb::json_echo_id(root);
    if (err == rfb::ResErr::ok && (cp.set_freq || cp.set_power) && this->core_.has_work()) err = rfb::ResErr::busy;
    if (err == rfb::ResErr::ok) {
      if (cp.set_rx) {
        if (cp.rx && !this->has_rx_) {
          err = rfb::ResErr::unsupported;  // no receiver_id configured
        } else {
          this->rx_enabled_ = cp.rx;
        }
      }
#ifdef RF_BRIDGE_HAS_RADIO
      if (err == rfb::ResErr::ok && cp.set_freq) {
        this->plan_.set_all(cp.freq_mhz);  // one frequency for every protocol and the receiver until reboot
        this->retune_(cp.freq_mhz);
      }
      if (err == rfb::ResErr::ok && cp.set_power) {
        this->power_dbm_ = cp.power_dbm;
        this->radio_->set_output_power(cp.power_dbm);
      }
#endif
    }
    // the payload (and so `id`) lives in `doc` until the end of this block
    rfb::InfoData state;
    this->fill_info_(&state);
    const size_t n = rfb::build_config_result(buf, sizeof buf, id, err, &state);
    ESP_LOGI(TAG, "config: %s", rfb::res_err_name(err));
    if (!this->publish_(this->t_cfg_result_, buf, n, 1, false)) ESP_LOGW(TAG, "config/result not published");
    if (err == rfb::ResErr::ok) this->publish_info_();
    return;
  }
  const size_t n = rfb::build_config_result(buf, sizeof buf, id, err, nullptr);
  ESP_LOGW(TAG, "config: payload too large (%u)", (unsigned) len);
  this->publish_(this->t_cfg_result_, buf, n, 1, false);
}

void RFBridge::retune_(float mhz) {
#ifdef RF_BRIDGE_HAS_RADIO
  if (this->radio_ == nullptr || !this->tuner_.retune_to(mhz)) return;
  ESP_LOGD(TAG, "retune to %.3f MHz", mhz);
  this->radio_->set_frequency(mhz * 1e6f);  // idle, write FREQ, back to RX (calibrates)
  this->radio_->set_output_power(this->power_dbm_);  // the PA table depends on the band
#endif
}

void RFBridge::send_one_frame_() {
  rfb::pulse_t buf[rfb::kMaxFramePulses];
  size_t n = 0;
  // Once per request: tune to the protocol's carrier before its first frame (a no-op if already there).
  const rfb::Protocol next = this->core_.next_protocol();
  if (next != rfb::Protocol::none) this->retune_(this->plan_.for_protocol(next));
  if (!this->core_.tick(millis(), buf, rfb::kMaxFramePulses, &n)) return;
  auto call = this->tx_->transmit();
  remote_base::RemoteTransmitData *data = call.get_data();
  for (size_t i = 0; i < n; i++) {
    if (buf[i] > 0)
      data->mark((uint32_t) buf[i]);
    else
      data->space((uint32_t) -buf[i]);
  }
  call.set_send_times(1);
  call.set_send_wait(0);
  call.perform();  // blocks for the duration of this one frame (bit-banged on ESP8266)
  rfb::TxResult r;
  if (this->core_.frame_sent(millis(), &r)) {
    // Back to the receive frequency, but only when nothing else is queued (the next request retunes if needed).
    if (!this->core_.has_work() && this->has_rx_ && this->rx_enabled_) this->retune_(this->plan_.rx);
    this->publish_tx_result_(r.id, true, rfb::ResErr::ok, r.frames, r.ms);
  }
}

bool RFBridge::tx_quiet_(uint32_t now) const {
  if (this->core_.active()) return true;
  return this->core_.ever_active() && (uint32_t)(now - this->core_.last_activity_ms()) < RX_QUIET_AFTER_TX_MS;
}

bool RFBridge::on_receive(remote_base::RemoteReceiveData data) {
  const uint32_t now = millis();
  if (!this->rx_enabled_ || this->tx_quiet_(now)) return false;
  const remote_base::RawTimings &raw = data.get_raw_data();
  const rfb::pulse_t *p = raw.data();
  size_t n = raw.size();
  if (n > 0 && p[0] < 0) {  // leading gap
    p++;
    n--;
  }
  rfb::Decoded d;
  if (n < 8 || !rfb::decode_any(p, n, &d)) return false;
  const char *why = rfb::rx_drop_reason(d);
  if (why != nullptr) {
    ESP_LOGV(TAG, "rx dropped: %s", why);
    return false;
  }
  if (!this->debounce_.accept(rfb::rx_fingerprint(d), now)) return false;
  char buf[256];
  const size_t len = rfb::build_rx(buf, sizeof buf, d, now, false, 0);
  ESP_LOGD(TAG, "rx %s", rfb::protocol_name(d.proto));
  this->publish_(this->t_rx_, buf, len, 0, false);
  return false;  // never consume: other listeners / dumpers still see the burst
}

}  // namespace rf_bridge
}  // namespace esphome
