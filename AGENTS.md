# AGENTS.md — Atom Echo Claude Link

Agent guide. Read `.agent/MEMORY.md` first each session, then this.

## What this is

TBOT's own project (public-grade repo). M5Stack Atom Echo = wireless push-to-talk mic +
notification chime + Claude-state LED for Claude Code. Three components, one contract:
**docs/PROTOCOL.md is the single source of truth** — change it first, then keep firmware,
daemon, and extension in lockstep (chime tables + message names are duplicated in
`firmware/src/main.cpp` and `daemon/atomecho/chimes.py` — they must stay identical).

## Structure

- `firmware/` — PlatformIO, Arduino core (espressif32@6.9.0, legacy I2S driver). Entry
  `src/main.cpp`; audio task owns ALL I2S (mic+speaker share GPIO33 — never touch I2S from
  another task); `provision.cpp` = ATOMCFG serial protocol + NVS.
- `daemon/` — Python ≥3.10 package `atomecho`, venv at `daemon/.venv`. aiohttp dual-listener:
  device WS 0.0.0.0:17845, API 127.0.0.1:17846. `virtual_mic.py` = PipeWire/Pulse plumbing.
  Blocking things (pactl, serial, sounddevice) stay off the event loop (executor).
- `vscode-extension/` — TypeScript, esbuild bundle, `ws` dependency. One file: `src/extension.ts`.
- `docs/PROTOCOL.md` — the contract. `README.md` — user-facing, full prose.

## Build / test / run

```bash
# firmware
cd firmware && pio run                                   # build
pio run -t upload --upload-port /dev/ttyUSB0             # flash
pio device monitor -b 115200                             # serial log
# daemon
cd daemon && .venv/bin/python -m pytest tests -q         # tests
.venv/bin/atomecho run -v                                # run foreground
.venv/bin/atomecho status | provision | chime | event    # poke it
# extension
cd vscode-extension && npm run typecheck && npm run build && npm run package   # -> .vsix
code --install-extension atom-echo-claude-1.0.0.vsix
```

## Hardware facts (don't relearn these)

- Atom Echo: ESP32-PICO-D4. Mic SPM1423 PDM: CLK=G33, DATA=G23. Speaker NS4168: BCLK=G19,
  LRCK=G33, DOUT=G22. **G33 shared → mic/speaker mutually exclusive.** Button=G39 (input-only,
  external pull-up, active LOW). LED SK6812 on G27 (NeoPixel GRB).
- I2S channel format must be `I2S_CHANNEL_FMT_ALL_RIGHT` (ONLY_RIGHT yields silence).
- SPM1423 has ~7000 LSB DC offset — DC-block HPF in `audio.cpp` before gain. Don't remove.
- Opening the serial port can reset the ESP32; provisioning waits 2.5 s for boot.
- Audio format everywhere: s16le mono 16 kHz, 320-sample (640-byte) frames.

## Environment gotchas (this dev machine)

- TBOT's LAN 10.0.101.0/24; a Tailscale node advertises that same subnet → replies to LAN
  peers would exit via tailscale0. Fixed by `ip rule ... priority 5000 lookup main`, persisted
  as system unit `atom-echo-lanfix.service`. If the device stops connecting, check
  `ip route get <device-ip>` first.
- PipeWire: daemon playback must land on `atomecho_sink`; PULSE_SINK is ignored by the
  PipeWire ALSA plugin — `route_own_stream()` force-moves by PID. Don't "simplify" it away.
- mDNS: advertise ONE physical-LAN IP only (ESP32 resolvers don't reliably expose all A
  records). Auto-detection excludes tun/tailscale/docker/veth adapters.

## Conventions

- Config parity: every daemon option lives in `config.py` dataclasses ⇄ `config.toml` ⇄
  `GET/PUT /config`; extension options in `package.json` `contributes.configuration`. New
  feature ⇒ new config knob in the matching place, README table updated.
- Chimes: named, defined in PROTOCOL.md, mirrored firmware+daemon. LED semantics likewise.
- Logging: daemon `logging` → console + rotating file; firmware `Serial.printf` with
  `[tag]` prefixes. Instrument new paths (e.g. `audio_rx` counters in /status).
- No UI beyond VSCode extension settings/status bar — match VSCode idioms, no custom webviews
  without TBOT's sign-off.
- Subagent tiering: Opus/top model for orchestration + hard reasoning (I2S/asyncio races),
  Sonnet for routine edits/search, Haiku for mechanical work.

## Standing rules (TBOT system — enforce)

- Caveman-compressed replies by default; full prose for READMEs/user docs/security warnings.
- Maintain `.agent/MEMORY.md` continuously; scratch files under `.agent/` only.
- Back up pre-existing files to `.agent/backups/` before editing; log revert steps per change.
- Use creds TBOT provides; never commit secrets; track used creds in `change-these-keys.md`.
- Main-Net only when a task needs his fleet; this is TBOT's own project (not client).
- Simplest viable path first; install deps autonomously; verify by running + reading logs.
- Warn with token/$ estimate before expensive actions. Confirm destructive/visible actions.
- Keep README/AGENTS/instructions in sync with structural changes.
