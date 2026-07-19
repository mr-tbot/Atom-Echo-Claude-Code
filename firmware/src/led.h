#pragma once
#include <Arduino.h>

// Claude-state LED semantics (see docs/PROTOCOL.md):
//   Ready     green solid       connected, Claude idle / done
//   Working   blue breathing    Claude is processing
//   Attention yellow pulse      Claude needs input
//   Error     red pulse         API error / WiFi or daemon disconnect
//   Streaming magenta solid     mic is LIVE (distinct from red = error)
//   Boot      orange pulse      WiFi connecting
//   Provision orange solid      no WiFi config yet
enum class LedState {
    Boot,
    Provision,
    Ready,
    Working,
    Attention,
    Error,
    Streaming,
    Chime,     // white flash while a chime plays
    Override   // daemon-set raw color/mode
};

void ledBegin();
void ledSet(LedState s);
void ledOverride(uint8_t r, uint8_t g, uint8_t b, const char* mode); // "solid"|"pulse"|"off"
void ledTick(); // call from loop, non-blocking
