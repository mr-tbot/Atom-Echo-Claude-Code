#include "buttonx.h"
#include "config.h"

// GPIO39 is input-only with an external pull-up on the Atom board; active LOW.
//
// Press taxonomy (multi-click window = DOUBLE_MS after each release):
//   Press       1 click   — reported once the window closes
//   DoublePress 2 clicks
//   TriplePress 3+ clicks
//   LongPress   held >= LONGPRESS_MS, fires while still held, cancels pending clicks
static bool stableState = HIGH;      // debounced level
static bool lastRaw = HIGH;
static uint32_t lastEdgeMs = 0;
static uint32_t pressedAtMs = 0;
static bool longFired = false;
static uint8_t clickCount = 0;
static uint32_t lastReleaseMs = 0;

void buttonBegin() {
    pinMode(PIN_BUTTON, INPUT);
}

ButtonEvent buttonPoll() {
    bool raw = digitalRead(PIN_BUTTON);
    uint32_t now = millis();
    if (raw != lastRaw) {
        lastRaw = raw;
        lastEdgeMs = now;
    }
    if ((now - lastEdgeMs) >= DEBOUNCE_MS && raw != stableState) {
        stableState = raw;
        if (stableState == LOW) {           // pressed
            pressedAtMs = now;
            longFired = false;
        } else {                            // released
            if (longFired) {
                clickCount = 0;
            } else if ((now - pressedAtMs) < LONGPRESS_MS) {
                clickCount++;
                lastReleaseMs = now;
            }
        }
    }
    // long press fires while held (cancels any pending clicks)
    if (stableState == LOW && !longFired && (now - pressedAtMs) >= LONGPRESS_MS) {
        longFired = true;
        clickCount = 0;
        return ButtonEvent::LongPress;
    }
    // click sequence resolves once the multi-click window closes
    if (clickCount > 0 && stableState == HIGH && (now - lastReleaseMs) >= DOUBLE_MS) {
        uint8_t n = clickCount;
        clickCount = 0;
        if (n == 1) return ButtonEvent::Press;
        if (n == 2) return ButtonEvent::DoublePress;
        return ButtonEvent::TriplePress;
    }
    return ButtonEvent::None;
}
