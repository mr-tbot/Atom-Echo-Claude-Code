// Atom Echo Claude Link — firmware entry point.
// Streams the mic to the daemon over WebSocket, reports button presses,
// plays chimes on request. See docs/PROTOCOL.md for the contract.
#include <Arduino.h>
#include <WiFi.h>
#include <ESPmDNS.h>
#include <mdns.h>
#include <ArduinoOTA.h>
#include <WebSocketsClient.h>
#include <ArduinoJson.h>
#include "config.h"
#include "provision.h"
#include "audio.h"
#include "led.h"
#include "buttonx.h"

enum class AppState { Provision, WifiConnecting, FindDaemon, WsConnecting, Online };

static AppState state = AppState::Provision;
static WebSocketsClient ws;
static IPAddress daemonIp;
static uint16_t daemonPort = DAEMON_PORT;
static uint32_t lastHeartbeat = 0;
static uint32_t lastMdnsTry = 0;
static uint32_t wifiAttemptAt = 0;
static uint32_t wsDownSince = 0;
static bool wsUp = false;
static bool daemonAuthed = false;  // daemon proved shared token (or auth disabled)
static bool otaReady = false;
static uint32_t ledRevertAt = 0;
static LedState semanticLed = LedState::Ready;  // daemon-driven Claude state

struct NamedChime { const char* name; ToneNote notes[6]; uint8_t count; };
// Must stay identical to the daemon's table in docs/PROTOCOL.md
static const NamedChime CHIMES[] = {
    {"connect",   {{523, 80}, {0, 30}, {784, 120}}, 3},
    {"complete",  {{784, 90}, {0, 20}, {1047, 90}, {0, 20}, {1319, 140}}, 5},
    {"attention", {{988, 150}, {0, 80}, {988, 150}, {0, 80}, {988, 150}}, 5},
    {"error",     {{330, 200}, {0, 40}, {262, 300}}, 3},
    {"voice_on",  {{660, 60}, {0, 20}, {880, 90}}, 3},
    {"voice_off", {{880, 60}, {0, 20}, {660, 90}}, 3},
    {"wipe",      {{880, 60}, {660, 60}, {440, 90}}, 3},
};

static void sendJson(JsonDocument& doc) {
    if (!wsUp) return;
    String out;
    serializeJson(doc, out);
    ws.sendTXT(out);
}

static void sendHello() {
    JsonDocument d;
    d["t"] = "hello";
    d["dev"] = "atom-echo";
    d["mac"] = WiFi.macAddress();
    d["fw"] = FIRMWARE_VERSION;
    d["proto"] = PROTO_VERSION;
    if (gCfg.token.length()) d["token"] = gCfg.token;
    sendJson(d);
}

static void sendButton(const char* ev) {
    JsonDocument d;
    d["t"] = "button";
    d["event"] = ev;
    sendJson(d);
}

static void sendState() {
    JsonDocument d;
    d["t"] = "state";
    d["streaming"] = audioWantStream();  // commanded state — actual flag flaps during chimes
    d["rssi"] = WiFi.RSSI();
    d["heap"] = ESP.getFreeHeap();
    sendJson(d);
}

static void flashChimeLed() {
    ledSet(LedState::Chime);
    ledRevertAt = millis() + 300;
}

static void restoreStateLed() {
    // wantStream, not isStreaming: a chime mid-stream clears the actual flag for
    // its whole duration and the mic-live LED must not flap to green meanwhile
    if (audioWantStream())       ledSet(LedState::Streaming);
    else if (wsUp)               ledSet(semanticLed);
    else                         ledSet(LedState::Error);
}

static void playNamedChime(const char* name) {
    for (const auto& c : CHIMES) {
        if (strcmp(c.name, name) == 0) {
            audioPlayTones(c.notes, c.count, gCfg.volume);
            flashChimeLed();
            return;
        }
    }
    Serial.printf("[chime] unknown: %s\n", name);
}

static void handleTextMessage(uint8_t* payload, size_t len) {
    JsonDocument doc;
    if (deserializeJson(doc, payload, len)) return;
    const char* t = doc["t"];
    if (!t) return;

    if (strcmp(t, "auth") == 0) {
        const char* tok = doc["token"] | "";
        daemonAuthed = (gCfg.token.length() == 0) || gCfg.token.equals(tok);
        if (!daemonAuthed) Serial.println("[auth] daemon token mismatch — mic locked");
    } else if (strcmp(t, "start_stream") == 0) {
        if (!daemonAuthed && gCfg.token.length()) {
            Serial.println("[auth] ignoring start_stream from unauthenticated daemon");
            return;
        }
        audioStartStream();
        ledSet(LedState::Streaming);
    } else if (strcmp(t, "stop_stream") == 0) {
        audioStopStream();
        restoreStateLed();
    } else if (strcmp(t, "chime") == 0) {
        const char* name = doc["name"];
        if (name) playNamedChime(name);
    } else if (strcmp(t, "tone") == 0) {
        ToneNote notes[MAX_TONE_NOTES];
        size_t n = 0;
        for (JsonObject o : doc["notes"].as<JsonArray>()) {
            if (n >= MAX_TONE_NOTES) break;
            notes[n].freq = o["f"] | 0;
            notes[n].ms = o["ms"] | 0;
            n++;
        }
        float vol = doc["vol"] | gCfg.volume;
        if (n) {
            audioPlayTones(notes, n, vol);
            flashChimeLed();
        }
    } else if (strcmp(t, "led") == 0) {
        const char* st = doc["state"];
        if (st) {
            if      (strcmp(st, "ready") == 0)     semanticLed = LedState::Ready;
            else if (strcmp(st, "working") == 0)   semanticLed = LedState::Working;
            else if (strcmp(st, "attention") == 0) semanticLed = LedState::Attention;
            else if (strcmp(st, "error") == 0)     semanticLed = LedState::Error;
            if (!audioWantStream()) restoreStateLed();
        } else {
            JsonArray rgb = doc["rgb"].as<JsonArray>();
            const char* mode = doc["mode"] | "solid";
            if (rgb.size() == 3) ledOverride(rgb[0], rgb[1], rgb[2], mode);
        }
    } else if (strcmp(t, "ping") == 0) {
        JsonDocument d;
        d["t"] = "pong";
        d["ts"] = doc["ts"];
        sendJson(d);
    }
}

static void wsEvent(WStype_t type, uint8_t* payload, size_t len) {
    switch (type) {
        case WStype_CONNECTED:
            Serial.printf("[ws] connected to %s:%u\n", daemonIp.toString().c_str(), daemonPort);
            wsUp = true;
            daemonAuthed = (gCfg.token.length() == 0);
            wsDownSince = 0;
            state = AppState::Online;
            sendHello();
            restoreStateLed();
            break;
        case WStype_DISCONNECTED:
            if (wsUp) Serial.println("[ws] disconnected");
            wsUp = false;
            if (!wsDownSince) wsDownSince = millis();
            audioStopStream();
            if (state == AppState::Online) state = AppState::WsConnecting;
            ledSet(LedState::Error);
            break;
        case WStype_TEXT:
            handleTextMessage(payload, len);
            break;
        default:
            break;
    }
}

static bool resolveViaHost() {
    if (!gCfg.host.length()) return false;
    IPAddress ip;
    if (ip.fromString(gCfg.host) || WiFi.hostByName(gCfg.host.c_str(), ip) == 1) {
        daemonIp = ip;
        daemonPort = DAEMON_PORT;
        Serial.printf("[cfg] daemon via static host %s:%u\n",
                      daemonIp.toString().c_str(), daemonPort);
        return true;
    }
    return false;
}

// Query mDNS via the raw IDF API so we can walk EVERY advertised A record and
// prefer one on our own subnet (the daemon may advertise VPN/docker IPs too).
static bool resolveViaMdns() {
    mdns_result_t* results = nullptr;
    if (mdns_query_ptr("_" MDNS_SERVICE, "_tcp", 3000, 8, &results) != ESP_OK || !results) {
        return false;
    }
    const uint32_t myNet = (uint32_t)WiFi.localIP() & (uint32_t)WiFi.subnetMask();
    const uint32_t mask = (uint32_t)WiFi.subnetMask();
    bool found = false, foundSameSubnet = false;
    for (mdns_result_t* r = results; r; r = r->next) {
        for (mdns_ip_addr_t* a = r->addr; a; a = a->next) {
            if (a->addr.type != ESP_IPADDR_TYPE_V4) continue;
            IPAddress ip(a->addr.u_addr.ip4.addr);
            bool same = (((uint32_t)ip) & mask) == myNet;
            if (!found || (same && !foundSameSubnet)) {
                daemonIp = ip;
                daemonPort = r->port ? r->port : DAEMON_PORT;
                found = true;
                foundSameSubnet = same;
            }
        }
    }
    mdns_query_results_free(results);
    if (found) {
        Serial.printf("[mdns] daemon at %s:%u%s\n", daemonIp.toString().c_str(), daemonPort,
                      foundSameSubnet ? "" : " (off-subnet!)");
    }
    return found;
}

// Alternates between mDNS and the provisioned static host on successive
// attempts, so a stale/unreachable mDNS answer can't wedge us forever.
static bool resolveDaemon() {
    static uint32_t attempt = 0;
    bool preferHost = (attempt++ & 1) && gCfg.host.length();
    if (preferHost && resolveViaHost()) return true;
    if (resolveViaMdns()) return true;
    return preferHost ? false : resolveViaHost();
}

static void startWs() {
    wsDownSince = 0;
    ws.begin(daemonIp.toString(), daemonPort, WS_PATH);
    ws.onEvent(wsEvent);
    ws.setReconnectInterval(3000);
    ws.enableHeartbeat(15000, 3000, 2);
    state = AppState::WsConnecting;
}

static void setupOta() {
    if (!gCfg.ota || otaReady) return;
    ArduinoOTA.setHostname("atom-echo-claude");
    if (gCfg.otaPass.length()) ArduinoOTA.setPassword(gCfg.otaPass.c_str());
    ArduinoOTA.begin();
    otaReady = true;
}

static void beginWifi() {
    WiFi.mode(WIFI_STA);
    WiFi.setAutoReconnect(true);
    WiFi.setSleep(false); // latency > power savings for a live mic
    WiFi.begin(gCfg.ssid.c_str(), gCfg.psk.c_str());
    wifiAttemptAt = millis();
    state = AppState::WifiConnecting;
    ledSet(LedState::Boot);
    Serial.printf("[wifi] connecting to %s\n", gCfg.ssid.c_str());
}

void setup() {
    Serial.begin(115200);
    delay(100);
    Serial.printf("\nAtom Echo Claude Link fw %s proto %d\n", FIRMWARE_VERSION, PROTO_VERSION);
    provisionLoad();
    ledBegin();
    buttonBegin();
    audioBegin();
    if (gCfg.ssid.length() == 0) {
        Serial.println("[cfg] no WiFi config — provisioning mode (send: ATOMCFG SET {...})");
        state = AppState::Provision;
        ledSet(LedState::Provision);
    } else {
        beginWifi();
    }
}

void loop() {
    ledTick();
    if (provisionPoll() && state == AppState::Provision && gCfg.ssid.length()) {
        delay(200);
        ESP.restart();
    }
    if (otaReady) ArduinoOTA.handle();

    switch (state) {
        case AppState::Provision:
            delay(10);
            return;

        case AppState::WifiConnecting:
            if (WiFi.status() == WL_CONNECTED) {
                Serial.printf("[wifi] up, ip %s rssi %d\n",
                              WiFi.localIP().toString().c_str(), WiFi.RSSI());
                MDNS.begin("atom-echo-claude");
                setupOta();
                state = AppState::FindDaemon;
                ledSet(LedState::Error);
                lastMdnsTry = 0;
            } else if (millis() - wifiAttemptAt > 20000) {
                Serial.println("[wifi] timeout, retrying");
                WiFi.disconnect();
                beginWifi();
            }
            break;

        case AppState::FindDaemon:
            if (WiFi.status() != WL_CONNECTED) { beginWifi(); break; }
            if (millis() - lastMdnsTry > MDNS_RETRY_MS || lastMdnsTry == 0) {
                lastMdnsTry = millis();
                if (resolveDaemon()) startWs();
            }
            break;

        case AppState::WsConnecting:
        case AppState::Online: {
            if (WiFi.status() != WL_CONNECTED) {
                ws.disconnect();
                beginWifi();
                break;
            }
            ws.loop();
            // daemon vanished for >30 s: its IP may have changed — re-resolve
            if (!wsUp && wsDownSince && millis() - wsDownSince > 30000) {
                ws.disconnect();
                wsDownSince = 0;
                state = AppState::FindDaemon;
                lastMdnsTry = 0;
                break;
            }
            ButtonEvent ev = buttonPoll();
            if (ev == ButtonEvent::Press) sendButton("press");
            else if (ev == ButtonEvent::DoublePress) sendButton("doublepress");
            else if (ev == ButtonEvent::TriplePress) sendButton("triplepress");
            else if (ev == ButtonEvent::LongPress) sendButton("longpress");

            if (wsUp && millis() - lastHeartbeat > HEARTBEAT_MS) {
                lastHeartbeat = millis();
                sendState();
            }
            // drain mic frames to the daemon
            static AudioFrame frame;
            int sent = 0;
            while (wsUp && sent < 8 && audioGetFrame(frame)) {
                ws.sendBIN((uint8_t*)frame.samples, FRAME_BYTES);
                sent++;
            }
            if (ledRevertAt && millis() > ledRevertAt) {
                ledRevertAt = 0;
                restoreStateLed();
            }
            break;
        }
    }
}
