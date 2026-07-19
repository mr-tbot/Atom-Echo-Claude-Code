#pragma once
#include <Arduino.h>

struct DeviceConfig {
    String ssid;
    String psk;
    String host;      // optional static daemon host; empty = mDNS only
    String token;     // shared secret with the daemon; empty = auth disabled
    bool   ota = false;
    String otaPass;
    float  volume;    // 0.0 - 1.0
    int    gain;      // mic software gain
};

extern DeviceConfig gCfg;

void provisionLoad();
// Poll Serial for ATOMCFG lines. Returns true if config changed (caller may reconnect).
bool provisionPoll();
