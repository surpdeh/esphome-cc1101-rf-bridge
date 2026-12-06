// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once
#include <string>

#include "esphome/components/remote_base/remote_base.h"
#include "esphome/core/component.h"

#include "bridge_core.h"

namespace esphome {
namespace cc1101 {
class CC1101Component;
}
namespace rf_bridge {

/// MQTT <-> RF glue. All logic that does not need ESPHome lives in bridge_core.h (host-tested).
class RFBridge : public Component, public remote_base::RemoteReceiverListener {
 public:
  void setup() override;
  void loop() override;
  void dump_config() override;
  // after mqtt (AFTER_WIFI) and the remote_* components, so subscriptions and the transmitter exist
  float get_setup_priority() const override { return setup_priority::LATE; }

  // remote_receiver listener: decode one burst and publish <base>/rx
  bool on_receive(remote_base::RemoteReceiveData data) override;

  void set_transmitter(remote_base::RemoteTransmitterBase *tx) { this->tx_ = tx; }
  void set_receiver(remote_base::RemoteReceiverBase *rx) { this->has_rx_ = rx != nullptr; }
  void set_radio(cc1101::CC1101Component *radio, float freq_mhz, float power_dbm) {
    this->radio_ = radio;
    this->tuner_.set_current(freq_mhz);  // what the YAML configured; setup() retunes to the receive frequency
    this->power_dbm_ = power_dbm;
  }
  /// Carrier per protocol and for the receiver, in MHz (only used together with set_radio()).
  void set_frequencies(float lucci_uc7216t, float lucci_213280, float somfy_rts, float rx) {
    this->plan_.mhz[0] = lucci_uc7216t;
    this->plan_.mhz[1] = lucci_213280;
    this->plan_.mhz[2] = somfy_rts;
    this->plan_.rx = rx;
  }
  void set_node(const char *node) { this->node_ = node; }
  void set_topic_prefix(const char *prefix) { this->prefix_ = prefix; }
  void set_max_queue(uint8_t n) { this->core_.set_capacity(n); }
  void set_rx_min_interval(uint32_t ms) { this->debounce_.set_interval(ms); }
  void set_max_payload(uint16_t n) { this->max_payload_ = n; }

  /// Entry point of both the MQTT subscriptions and the rf_bridge.inject action.
  /// topic_suffix: "tx/set" or "config/set". payload need not be NUL terminated (len is used).
  void handle_message(const char *topic_suffix, const char *payload, size_t len);

 protected:
  void handle_tx_(const char *payload, size_t len);
  void handle_config_(const char *payload, size_t len);
  void send_one_frame_();
  bool publish_(const std::string &topic, const char *text, size_t len, uint8_t qos, bool retain);
  void publish_tx_result_(const char *id, bool ok, rfb::ResErr err, unsigned frames, uint32_t ms);
  void publish_info_();
  void fill_info_(rfb::InfoData *i) const;
  bool tx_quiet_(uint32_t now) const;
  void retune_(float mhz);  // no-op when the radio is already there or there is no radio

  remote_base::RemoteTransmitterBase *tx_{nullptr};
  cc1101::CC1101Component *radio_{nullptr};
  bool has_rx_{false};
  bool rx_enabled_{true};
  bool was_connected_{false};
  rfb::FreqPlan plan_;
  rfb::FreqTracker tuner_;
  float power_dbm_{0};
  uint16_t max_payload_{512};
  const char *node_{nullptr};
  const char *prefix_{"rfbridge"};
  std::string t_status_, t_tx_set_, t_tx_result_, t_rx_, t_info_, t_cfg_set_, t_cfg_result_;
  rfb::BridgeCore core_;
  rfb::RxDebounce debounce_;
};

}  // namespace rf_bridge
}  // namespace esphome
