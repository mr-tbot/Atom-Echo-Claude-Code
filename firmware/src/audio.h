#pragma once
#include <Arduino.h>
#include "config.h"

struct ToneNote {
    uint16_t freq;  // Hz, 0 = rest
    uint16_t ms;
};

struct AudioFrame {
    int16_t samples[FRAME_SAMPLES];
};

// All I2S ownership lives in a dedicated task (mic and speaker share GPIO33 and
// cannot coexist). Other code talks to it only through these functions.
void audioBegin();
void audioStartStream();
void audioStopStream();
bool audioIsStreaming();   // actual (false while a chime borrows the I2S bus)
bool audioWantStream();    // daemon-commanded state — use for UI/LED decisions
void audioPlayTones(const ToneNote* notes, size_t count, float vol); // async, queued
bool audioGetFrame(AudioFrame& f); // non-blocking; main loop drains for WS send
