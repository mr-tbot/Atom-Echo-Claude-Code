# instructions.md — dev playbook

## Direction (agreed 2026-07-19)

WiFi (not Bluetooth) transport — ESP32 classic-BT HFP mic is fragile, BLE audio unsupported;
WiFi WebSocket is lower-latency and cross-platform. Python daemon owns all state (streaming is
daemon-authoritative; device only reports button presses). VSCode extension does the in-editor
trigger (no OS keystroke injection needed on Wayland); optional pynput fallback for
non-VSCode use. Chimes synthesized on-device (tone tables), not streamed.

## Extending

- **New protocol message** → docs/PROTOCOL.md first → firmware `handleTextMessage` /
  `_device_message` in daemon → bump `PROTO_VERSION` only on breaking changes.
- **New chime** → PROTOCOL.md table + `CHIMES[]` in firmware/main.cpp + daemon/chimes.py.
- **New daemon option** → dataclass in config.py (+ default), README table; if the extension
  should surface it, add a command or setting there too.
- **New event source** (beyond Claude hooks) → POST /event/{name}; map LED in EVENT_LED,
  chime in EVENT_CHIMES + ChimesCfg.
- **Firmware OTA** — enable with `atomecho provision --ota --ota-pass <pw>`, then
  `pio run -t upload --upload-port <device-ip>` (espota). USB flash always works.

## Gotchas (hard-won, do not rediscover)

1. GPIO33 is shared mic/speaker — all I2S through the audio task's command queue, never direct.
2. `I2S_CHANNEL_FMT_ALL_RIGHT` or you get zeros. DC-block HPF stays.
3. PipeWire ALSA plugin ignores PULSE_SINK → `route_own_stream()` moves our sink-input by PID.
4. mDNS: one LAN IP only; ESP32 won't walk multiple A records reliably. Firmware alternates
   mDNS ↔ static host between attempts as a self-heal.
5. Tailscale subnet-route on 10.0.101.0/24 breaks LAN replies on the dev box —
   `atom-echo-lanfix.service` pins the LAN /24 to the main routing table.
6. TaskStop/SIGKILL skips daemon cleanup → default source may stay `atomecho_mic`;
   `restore_default_source()` self-heals on next stop, `make_default_source` never records our
   own mic as "previous".
7. Ctrl+D reaches Claude Code via `workbench.action.terminal.sendSequence` with `""` to
   a terminal whose name matches /claude/i. Panel (non-terminal) mode can't be injected —
   configure `atomEcho.trigger.commandId` instead.
8. Keep hook curl commands `-m 2 ... || true` — a down daemon must never block Claude Code.

## Verification checklist (after changes)

- `pio run` clean; flash; serial shows `[wifi] up` → `[mdns]/[cfg]` → `[ws] connected`.
- `atomecho status`: device connected, `audio_rx.frames` climbing while `voice start`.
- `parec --device=atomecho_mic ...` capture: mean≈0, quiet rms < 300, speech peaks >> floor.
- `atomecho chime complete` audible; chime mid-stream: frames keep climbing after.
- `atomecho event working|complete|attention|error` → LED blue-breathing/green/yellow/red.
- Extension: status bar cycles disconnected → Echo → Echo LIVE; button press focuses Claude
  terminal and toggles voice (watch "Atom Echo" output channel).
- `daemon/.venv/bin/python -m pytest daemon/tests -q` green.
