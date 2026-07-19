#include "led.h"
#include "config.h"
#include <Adafruit_NeoPixel.h>

static Adafruit_NeoPixel px(1, PIN_LED, NEO_GRB + NEO_KHZ800);
static LedState state = LedState::Boot;
static uint8_t ovR, ovG, ovB;
static bool ovPulse = false;
static uint32_t lastTick = 0;

void ledBegin() {
    px.begin();
    px.setBrightness(255);
    px.show();
}

void ledSet(LedState s) {
    state = s;
}

void ledOverride(uint8_t r, uint8_t g, uint8_t b, const char* mode) {
    if (strcmp(mode, "off") == 0) { r = g = b = 0; }
    ovR = r; ovG = g; ovB = b;
    ovPulse = strcmp(mode, "pulse") == 0;
    state = LedState::Override;
}

// triangle wave 0..255 with period ~2 s
static uint8_t pulseLevel() {
    uint32_t t = millis() % 2000;
    return t < 1000 ? (t * 255) / 1000 : ((2000 - t) * 255) / 1000;
}

static void apply(uint8_t r, uint8_t g, uint8_t b, bool pulse, uint8_t floorLvl = 10) {
    uint16_t lvl = pulse ? max(pulseLevel(), floorLvl) : 255;
    px.setPixelColor(0, (r * lvl) / 255, (g * lvl) / 255, (b * lvl) / 255);
    px.show();
}

void ledTick() {
    uint32_t now = millis();
    if (now - lastTick < 20) return;
    lastTick = now;
    switch (state) {
        case LedState::Boot:      apply(255, 100, 0, true); break;   // orange pulse
        case LedState::Provision: apply(255, 100, 0, false); break;  // orange solid
        case LedState::Ready:     apply(0, 60, 0, false); break;     // green solid
        case LedState::Working:   apply(0, 60, 255, true); break;    // blue breathing
        case LedState::Attention: apply(255, 180, 0, true); break;   // yellow pulse
        case LedState::Error:     apply(255, 0, 0, true); break;     // red pulse
        case LedState::Streaming: apply(255, 0, 180, false); break;  // magenta: mic LIVE
        case LedState::Chime:     apply(255, 255, 255, false); break;
        case LedState::Override:  apply(ovR, ovG, ovB, ovPulse); break;
    }
}
