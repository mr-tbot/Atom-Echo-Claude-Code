#include "audio.h"
#include "provision.h"
#include <driver/i2s.h>
#include <math.h>

enum class I2sMode { None, Mic, Speaker };

struct AudioCmd {   // tone requests only — stream on/off is desired-state, not a command
    ToneNote notes[MAX_TONE_NOTES];
    uint8_t count;
    float vol;
};

static QueueHandle_t cmdQueue;
static QueueHandle_t frameQueue;
// Desired-state model: the WS side sets wantStream; the audio task reconciles.
// A burst of queued tones can never eat a start/stop command this way.
static volatile bool wantStream = false;
static volatile bool streaming = false;
static I2sMode mode = I2sMode::None;

// One-pole DC-blocking high-pass state — the SPM1423 PDM path carries a large
// DC offset (~7000 LSB) that would swamp the signal once gain is applied.
static float hpPrevIn = 0.0f, hpPrevOut = 0.0f;

static void i2sUninstall() {
    if (mode != I2sMode::None) {
        i2s_driver_uninstall(I2S_NUM_0);
        mode = I2sMode::None;
    }
}

static bool i2sMicInstall() {
    i2sUninstall();
    i2s_config_t c = {};
    c.mode = (i2s_mode_t)(I2S_MODE_MASTER | I2S_MODE_RX | I2S_MODE_PDM);
    c.sample_rate = SAMPLE_RATE;
    c.bits_per_sample = I2S_BITS_PER_SAMPLE_16BIT;
    c.channel_format = I2S_CHANNEL_FMT_ALL_RIGHT;
    c.communication_format = I2S_COMM_FORMAT_STAND_I2S;
    c.intr_alloc_flags = ESP_INTR_FLAG_LEVEL1;
    c.dma_buf_count = 8;
    c.dma_buf_len = 160;
    if (i2s_driver_install(I2S_NUM_0, &c, 0, NULL) != ESP_OK) return false;
    i2s_pin_config_t p = {};
    p.mck_io_num = I2S_PIN_NO_CHANGE;
    p.bck_io_num = I2S_PIN_NO_CHANGE;
    p.ws_io_num = PIN_MIC_CLK;
    p.data_out_num = I2S_PIN_NO_CHANGE;
    p.data_in_num = PIN_MIC_DATA;
    if (i2s_set_pin(I2S_NUM_0, &p) != ESP_OK) return false;
    i2s_set_clk(I2S_NUM_0, SAMPLE_RATE, I2S_BITS_PER_SAMPLE_16BIT, I2S_CHANNEL_MONO);
    hpPrevIn = hpPrevOut = 0.0f;
    mode = I2sMode::Mic;
    return true;
}

static bool i2sSpeakerInstall() {
    i2sUninstall();
    i2s_config_t c = {};
    c.mode = (i2s_mode_t)(I2S_MODE_MASTER | I2S_MODE_TX);
    c.sample_rate = SAMPLE_RATE;
    c.bits_per_sample = I2S_BITS_PER_SAMPLE_16BIT;
    c.channel_format = I2S_CHANNEL_FMT_ALL_RIGHT;
    c.communication_format = I2S_COMM_FORMAT_STAND_I2S;
    c.intr_alloc_flags = ESP_INTR_FLAG_LEVEL1;
    c.dma_buf_count = 8;
    c.dma_buf_len = 160;
    c.tx_desc_auto_clear = true;
    if (i2s_driver_install(I2S_NUM_0, &c, 0, NULL) != ESP_OK) return false;
    i2s_pin_config_t p = {};
    p.mck_io_num = I2S_PIN_NO_CHANGE;
    p.bck_io_num = PIN_SPK_BCLK;
    p.ws_io_num = PIN_SPK_LRCK;
    p.data_out_num = PIN_SPK_DOUT;
    p.data_in_num = I2S_PIN_NO_CHANGE;
    if (i2s_set_pin(I2S_NUM_0, &p) != ESP_OK) return false;
    i2s_zero_dma_buffer(I2S_NUM_0);
    mode = I2sMode::Speaker;
    return true;
}

// Render one tone sequence synchronously (runs inside the audio task).
static void playTonesBlocking(const AudioCmd& cmd) {
    if (!i2sSpeakerInstall()) return;
    static int16_t buf[FRAME_SAMPLES];
    const int rampSamples = SAMPLE_RATE * 5 / 1000; // 5 ms attack/decay, kills clicks
    for (uint8_t n = 0; n < cmd.count; n++) {
        const ToneNote& note = cmd.notes[n];
        uint16_t ms = min(note.ms, (uint16_t)MAX_NOTE_MS);  // hostile/huge values can't freeze the task
        int total = (int)((int64_t)SAMPLE_RATE * ms / 1000);
        float phase = 0, step = 2.0f * (float)M_PI * note.freq / SAMPLE_RATE;
        int done = 0;
        while (done < total) {
            int chunk = min(FRAME_SAMPLES, total - done);
            for (int i = 0; i < chunk; i++) {
                float env = 1.0f;
                int idx = done + i;
                if (idx < rampSamples) env = (float)idx / rampSamples;
                else if (idx > total - rampSamples) env = (float)(total - idx) / rampSamples;
                float s = note.freq == 0 ? 0.0f : sinf(phase) * env * cmd.vol;
                buf[i] = (int16_t)(s * 30000.0f);
                phase += step;
                if (phase > 2.0f * (float)M_PI) phase -= 2.0f * (float)M_PI;
            }
            size_t written = 0;
            i2s_write(I2S_NUM_0, buf, chunk * 2, &written, portMAX_DELAY);
            done += chunk;
        }
    }
    // let the DMA drain before tearing the driver down (8 bufs x 160 samples = 80 ms backlog)
    delay(90);
    i2sUninstall();
}

static void audioTask(void*) {
    AudioCmd cmd;
    static AudioFrame frame;
    for (;;) {
        // tones first — they borrow the I2S peripheral
        while (xQueueReceive(cmdQueue, &cmd, 0) == pdTRUE) {
            bool wasStreaming = streaming;
            if (wasStreaming) streaming = false;
            playTonesBlocking(cmd);
            if (wasStreaming && wantStream) {
                if (i2sMicInstall()) streaming = true;
            }
        }
        // reconcile desired vs actual stream state
        if (wantStream && !streaming) {
            if (i2sMicInstall()) streaming = true;
        } else if (!wantStream && streaming) {
            streaming = false;
            i2sUninstall();
            xQueueReset(frameQueue);
        }
        if (streaming && mode == I2sMode::Mic) {
            size_t got = 0;
            // blocks on DMA — paces the loop at frame rate
            if (i2s_read(I2S_NUM_0, frame.samples, FRAME_BYTES, &got, pdMS_TO_TICKS(100)) == ESP_OK
                && got == FRAME_BYTES) {
                int gain = gCfg.gain;
                for (int i = 0; i < FRAME_SAMPLES; i++) {
                    float in = (float)frame.samples[i];
                    float out = in - hpPrevIn + 0.995f * hpPrevOut;  // DC-block HPF
                    hpPrevIn = in;
                    hpPrevOut = out;
                    int32_t v = (int32_t)(out * gain);
                    frame.samples[i] = (int16_t)constrain(v, -32768, 32767);
                }
                if (xQueueSend(frameQueue, &frame, 0) != pdTRUE) {
                    AudioFrame scrap;
                    xQueueReceive(frameQueue, &scrap, 0); // drop oldest, keep latency bounded
                    xQueueSend(frameQueue, &frame, 0);
                }
            }
        } else {
            vTaskDelay(pdMS_TO_TICKS(10));
        }
    }
}

void audioBegin() {
    cmdQueue = xQueueCreate(8, sizeof(AudioCmd));
    frameQueue = xQueueCreate(AUDIO_QUEUE_LEN, sizeof(AudioFrame));
    xTaskCreatePinnedToCore(audioTask, "audio", 8192, NULL, 3, NULL, 1);
}

void audioStartStream() {
    wantStream = true;
}

void audioStopStream() {
    wantStream = false;
}

bool audioIsStreaming() {
    return streaming;
}

bool audioWantStream() {
    return wantStream;
}

void audioPlayTones(const ToneNote* notes, size_t count, float vol) {
    AudioCmd c = {};
    c.count = (uint8_t)min(count, (size_t)MAX_TONE_NOTES);
    memcpy(c.notes, notes, c.count * sizeof(ToneNote));
    c.vol = constrain(vol, 0.0f, 1.0f);
    if (xQueueSend(cmdQueue, &c, pdMS_TO_TICKS(50)) != pdTRUE) {
        Serial.println("[audio] tone queue full — chime dropped");
    }
}

bool audioGetFrame(AudioFrame& f) {
    return xQueueReceive(frameQueue, &f, 0) == pdTRUE;
}
