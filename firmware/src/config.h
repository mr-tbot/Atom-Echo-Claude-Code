#pragma once

// ---------- Hardware: M5Stack ATOM Echo ----------
// Mic: SPM1423 (PDM)         Speaker amp: NS4168 (I2S)
// NOTE: GPIO33 is shared between mic PDM CLK and speaker LRCK.
// Mic and speaker are mutually exclusive; the audio task owns the switch.
#define PIN_BUTTON      39   // input-only, external pull-up, active LOW
#define PIN_LED         27   // SK6812 single pixel
#define PIN_MIC_CLK     33   // PDM clock
#define PIN_MIC_DATA    23   // PDM data
#define PIN_SPK_BCLK    19
#define PIN_SPK_LRCK    33
#define PIN_SPK_DOUT    22

// ---------- Audio ----------
#define SAMPLE_RATE     16000
#define FRAME_SAMPLES   320                       // 20 ms
#define FRAME_BYTES     (FRAME_SAMPLES * 2)       // s16le mono
#define AUDIO_QUEUE_LEN 24                        // ~480 ms of buffered frames
#define MAX_TONE_NOTES  32
#define MAX_NOTE_MS     2000   // clamp per-note duration — audio task must stay responsive

// ---------- Protocol ----------
#define PROTO_VERSION   1
#define DAEMON_PORT     17845
#define WS_PATH         "/device"
#define MDNS_SERVICE    "atomecho-claude"         // _atomecho-claude._tcp
#define HEARTBEAT_MS    5000
#define MDNS_RETRY_MS   10000

// ---------- Input ----------
#define DEBOUNCE_MS     30
#define LONGPRESS_MS    1500
#define DOUBLE_MS       400    // max gap between clicks of a double press

// ---------- Defaults (overridable via provisioning / NVS) ----------
#define DEFAULT_VOLUME  0.7f
#define DEFAULT_GAIN    6      // software mic gain multiplier
