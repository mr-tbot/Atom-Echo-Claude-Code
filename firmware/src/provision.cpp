#include "provision.h"
#include "config.h"
#include <Preferences.h>
#include <ArduinoJson.h>

DeviceConfig gCfg;
static Preferences prefs;
static String lineBuf;

void provisionLoad() {
    prefs.begin("atomcfg", true);
    gCfg.ssid    = prefs.getString("ssid", "");
    gCfg.psk     = prefs.getString("psk", "");
    gCfg.host    = prefs.getString("host", "");
    gCfg.token   = prefs.getString("token", "");
    gCfg.ota     = prefs.getBool("ota", false);
    gCfg.otaPass = prefs.getString("otapass", "");
    gCfg.volume  = prefs.getFloat("vol", DEFAULT_VOLUME);
    gCfg.gain    = prefs.getInt("gain", DEFAULT_GAIN);
    prefs.end();
}

static void provisionSave() {
    prefs.begin("atomcfg", false);
    prefs.putString("ssid", gCfg.ssid);
    prefs.putString("psk", gCfg.psk);
    prefs.putString("host", gCfg.host);
    prefs.putString("token", gCfg.token);
    prefs.putBool("ota", gCfg.ota);
    prefs.putString("otapass", gCfg.otaPass);
    prefs.putFloat("vol", gCfg.volume);
    prefs.putInt("gain", gCfg.gain);
    prefs.end();
}

static void handleCommand(const String& cmd) {
    if (cmd == "GET") {
        JsonDocument doc;
        doc["ssid"] = gCfg.ssid;
        doc["psk"]  = gCfg.psk.length() ? "********" : "";
        doc["host"] = gCfg.host;
        doc["token"] = gCfg.token.length() ? "********" : "";
        doc["ota"]  = gCfg.ota;
        doc["vol"]  = gCfg.volume;
        doc["gain"] = gCfg.gain;
        doc["fw"]   = FIRMWARE_VERSION;
        String out;
        serializeJson(doc, out);
        Serial.print("ATOMCFG CFG ");
        Serial.println(out);
        return;
    }
    if (cmd == "REBOOT") {
        Serial.println("ATOMCFG OK");
        Serial.flush();
        delay(100);
        ESP.restart();
        return;
    }
    if (cmd.startsWith("SET ")) {
        JsonDocument doc;
        DeserializationError err = deserializeJson(doc, cmd.substring(4));
        if (err) {
            Serial.print("ATOMCFG ERR bad json: ");
            Serial.println(err.c_str());
            return;
        }
        if (doc["ssid"].is<const char*>())  gCfg.ssid    = doc["ssid"].as<String>();
        if (doc["psk"].is<const char*>())   gCfg.psk     = doc["psk"].as<String>();
        if (doc["host"].is<const char*>())  gCfg.host    = doc["host"].as<String>();
        if (doc["token"].is<const char*>()) gCfg.token   = doc["token"].as<String>();
        if (doc["ota"].is<bool>())          gCfg.ota     = doc["ota"].as<bool>();
        if (doc["ota_pass"].is<const char*>()) gCfg.otaPass = doc["ota_pass"].as<String>();
        if (doc["vol"].is<float>())         gCfg.volume  = constrain(doc["vol"].as<float>(), 0.0f, 1.0f);
        if (doc["gain"].is<int>())          gCfg.gain    = constrain(doc["gain"].as<int>(), 1, 32);
        provisionSave();
        Serial.println("ATOMCFG OK");
        return;
    }
    Serial.println("ATOMCFG ERR unknown command");
}

bool provisionPoll() {
    bool changed = false;
    while (Serial.available()) {
        char c = (char)Serial.read();
        if (c == '\n' || c == '\r') {
            if (lineBuf.startsWith("ATOMCFG ")) {
                handleCommand(lineBuf.substring(8));
                changed = true;
            }
            lineBuf = "";
        } else if (lineBuf.length() < 1024) {
            lineBuf += c;
        }
    }
    return changed;
}
