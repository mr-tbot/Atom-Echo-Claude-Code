# Changelog

## v1.1.0 — 2026-07-19 (initial public release)

First release. Everything below shipped together after a single very long day of
hardware bring-up, adversarial review, and live debugging.

### Core

- **ESP32 firmware** (M5Stack Atom Echo): WiFi WebSocket mic streaming (16 kHz s16le,
  20 ms frames), on-device chime synthesis, Claude-state RGB LED, mDNS daemon discovery
  with same-subnet preference and static-host fallback, serial (`ATOMCFG`) provisioning
  to NVS, optional ArduinoOTA, DC-blocking high-pass + software mic gain.
- **Python daemon** (`atomecho`): device WebSocket server + localhost/LAN REST+WS API,
  automatic virtual microphone on Linux (PipeWire/Pulse null-sink + remap-source, with
  deterministic own-stream routing), BlackHole/VB-Cable detection on macOS/Windows,
  zeroconf advertisement (VPN/docker adapters excluded), Claude Code hook installer
  (Stop / Notification / UserPromptSubmit), systemd user service with standby takeover,
  serial provisioning (CLI + API), single-instance safety.
- **VSCode extension**: status bar device/stream state, exactly-one-window trigger
  routing by focus, daemon auto-start, in-editor daemon settings editor, guided USB
  provisioning wizard, remote daemon support (URL + token).

### Button gestures

- press — voice on / pause (transcript stays in the input)
- double press — cycle target VSCode window (raises it via wmctrl)
- triple press — wipe the input and start over (descending chime)
- long press — send the prompt (dictation stop + Enter)

### Integrations & modes

- Claude Code voice mode driven via its internal `claude-vscode.toggleDictation` command.
- LED semantics from Claude Code hooks: green ready · blue breathing working · yellow
  pulse needs-input · red pulse error/disconnect · magenta mic-live.
- Standalone mode: per-gesture OS key combos (`[actions]` config) — use the button with
  any software, no VSCode required.
- Remote VSCode instances over LAN/VPN (`network.api_bind` + `network.api_token`);
  Tailscale or SSH tunnel recommended for WAN.

### Security

- Device⇄daemon shared-token pairing (both directions: fake devices rejected, spoofed
  daemons can't turn on the mic).
- API CSRF header guard + optional bearer token (constant-time compare).
- Extension execution-related settings are machine-scoped (workspace settings from a
  cloned repo cannot execute commands).
