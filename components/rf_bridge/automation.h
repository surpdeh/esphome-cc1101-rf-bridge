// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once
#include "esphome/core/automation.h"
#include "rf_bridge.h"

namespace esphome::rf_bridge {

// rf_bridge.inject: feeds a payload to the same handler the MQTT subscriptions use (no network needed).
template<typename... Ts> class InjectAction : public Action<Ts...> {
 public:
  explicit InjectAction(RFBridge *parent) : parent_(parent) {}
  TEMPLATABLE_VALUE(std::string, payload)
  void set_topic(const char *topic) { this->topic_ = topic; }

  void play(const Ts &...x) override {
    const std::string payload = this->payload_.value(x...);
    this->parent_->handle_message(this->topic_, payload.c_str(), payload.size());
  }

 protected:
  RFBridge *parent_;
  const char *topic_{"tx/set"};
};

}  // namespace esphome::rf_bridge
