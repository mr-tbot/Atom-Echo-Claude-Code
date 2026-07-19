# Atom Echo ↔ Daemon ↔ Clients — Protocol v1

Single source of truth for every component. Firmware, daemon, and the VSCode extension must all
conform to this document. Bump `proto` on breaking changes.

## Topology

```
┌────────────┐  WiFi / WebSocket   ┌──────────────┐  HTTP + WS (localhost)  ┌──────────────────┐
│ Atom Echo  │ ◄─────────────────► │  Daemon      │ ◄─────────────────────► │ VSCode extension │
│ (firmware) │   ws://host:17845   │  (Python)    │   http://127.0.0.1:17846│ Claude Code hooks│
└────────────┘                     └──────────────┘                         └──────────────────┘
                                        │
                                        ▼
                                  Virtual microphone
                                  (PipeWire/Pulse null-sink + remap-source,
                                   BlackHole on macOS, VB-Cable on Windows)
```

- **Device port 17845** — binds `0.0.0.0` (device must reach it over LAN). WebSocket path: `/device`.
- **Local API port 17846** — binds `127.0.0.1` only. REST + WebSocket push at `/ws`.

## Discovery

Daemon advertises mDNS service `_atomecho-claude._tcp.local.` on port 17845 with TXT `proto=1`.
Firmware resolution order:
1. mDNS query for `_atomecho-claude._tcp`
2. Static `host` from NVS (set via provisioning)

## Audio format

Raw PCM, **s16le, mono, 16000 Hz**. One WebSocket **binary** frame = one audio chunk of
**320 samples (20 ms, 640 bytes)**. No header — any binary frame on `/device` is audio.

## Device ↔ Daemon messages (WebSocket text frames, JSON)

### Device → Daemon
| msg | schema | notes |
|---|---|---|
| hello | `{"t":"hello","dev":"atom-echo","mac":"AA:BB:..","fw":"1.0.0","proto":1,"token":"<secret>"}` | first message after connect; `token` present when auth is provisioned |
| button | `{"t":"button","event":"press"\|"doublepress"\|"triplepress"\|"longpress"}` | clicks resolve 400 ms after the last release (1/2/3+ clicks); longpress = held 1500 ms |
| state | `{"t":"state","streaming":bool,"rssi":int,"heap":int}` | heartbeat every 5 s |
| pong | `{"t":"pong","ts":<echo>}` | reply to ping |

### Daemon → Device
| msg | schema | notes |
|---|---|---|
| auth | `{"t":"auth","token":"<secret>"}` | sent right after accepting hello; device refuses `start_stream` until the token matches (when provisioned) |
| start_stream | `{"t":"start_stream"}` | device switches I2S to PDM RX and streams |
| stop_stream | `{"t":"stop_stream"}` | device stops mic |
| chime | `{"t":"chime","name":"complete"\|"attention"\|"error"\|"connect"}` | named on-device chime |
| tone | `{"t":"tone","notes":[{"f":880,"ms":120},{"f":0,"ms":40}],"vol":0.6}` | custom sequence; `f:0` = rest; max 32 notes |
| led | `{"t":"led","state":"ready"\|"working"\|"attention"\|"error"}` | semantic Claude-state LED (persists; daemon sends on hello + every /event) |
| led (raw) | `{"t":"led","rgb":[0,255,0],"mode":"solid"\|"pulse"\|"off"}` | raw override until next state change |
| ping | `{"t":"ping","ts":123}` | keepalive, every 10 s |

**Streaming is daemon-authoritative.** Button press → device only *reports* it; daemon decides and
sends `start_stream`/`stop_stream`. Device MUST NOT stream unprompted.

**I2S constraint (hardware):** mic (PDM RX, CLK=G33/DATA=G23) and speaker (TX, BCLK=G19/LRCK=G33/
DOUT=G22) share GPIO33 — mutually exclusive. If a chime arrives mid-stream the device pauses the
mic, plays the chime, resumes streaming, without daemon involvement.

## Daemon local API (127.0.0.1:17846)

| method + path | body | effect |
|---|---|---|
| `GET /status` | – | `{"device":{"connected":bool,"mac":str,"fw":str,"rssi":int},"streaming":bool,"virtual_mic":{"ok":bool,"name":str},"proto":1}` |
| `POST /voice/toggle` | – | toggle streaming (clients learn via the `stream` push event) |
| `POST /voice/start` | – | start streaming |
| `POST /voice/stop` | – | stop streaming |
| `POST /event/{name}` | optional `{}` | play mapped chime for event: `complete`, `attention`, `error` (Claude Code hooks call this) |
| `POST /chime` | `{"name":..}` or `{"notes":[..],"vol":..}` | direct chime |
| `GET /config` | – | full config JSON |
| `PUT /config` | partial config JSON | merge + persist + apply |
| `WS /ws` | – | push events to clients |

### Client → daemon messages (on `/ws`)
| msg | schema | notes |
|---|---|---|
| focus | `{"t":"focus","focused":bool}` | sent on connect + every window focus change; daemon uses it to route `trigger` to exactly one window |

### Daemon → client push events (on `/ws`)
| event | schema | notes |
|---|---|---|
| button | `{"t":"button","event":"press"\|"doublepress"\|"triplepress"\|"longpress"}` | status broadcast to ALL clients — do not act on it |
| trigger | `{"t":"trigger","event":"press"\|"longpress"\|"triplepress"}` | sent to ONE client (double-press override, else focused, else most-recently-focused) — the act-on signal |
| window | `{"t":"window","name":str}` | double press cycled the button target to this window (daemon also raises it via wmctrl) |

| device | `{"t":"device","connected":bool,"mac":str}` | device link state |
| stream | `{"t":"stream","on":bool}` | mic stream state |
| event_played | `{"t":"event_played","name":str}` | an /event fired |

### Button semantics (daemon-side policy)

| gesture | effect |
|---|---|
| press | toggle voice: start mic + dictation, or pause (mic off, transcribed text stays in the input) |
| long press | send: extension stops dictation + focuses input, daemon stops mic, waits `trigger.send_delay_ms`, presses Enter (xdotool / pynput) |
| double press | cycle button target to the next VSCode window: daemon retargets triggers + raises the window (wmctrl); a real window-focus change clears the override |
| triple press | start over: extension stops dictation, daemon stops mic + plays `wipe`, waits `trigger.send_delay_ms`, then ctrl+a backspace clears the Claude input (`trigger.clear_input` disables) |

## Authentication

A shared secret pairs one device with one daemon. The daemon auto-generates
`network.device_token` on first run; `atomecho provision` writes it to the device NVS by
default (`--no-token` disables auth, `--token X` overrides).

- Device → daemon: `hello.token` must match or the daemon closes with code 4401.
- Daemon → device: `auth.token` must match or the device ignores `start_stream` (mic stays
  cold against a spoofed mDNS daemon; chimes/LED are deliberately still allowed).
- Empty token on a side disables that side's check (backwards compatible).

All state-changing local API calls (`POST`/`PUT`) require the header `X-AtomEcho: 1` — a
CSRF guard: browsers cannot send it cross-origin without a CORS preflight the daemon never
answers.

## Serial provisioning (115200 baud)

Firmware listens for lines starting `ATOMCFG `:
- `ATOMCFG SET {"ssid":"..","psk":"..","host":"..","token":"..","ota":false,"ota_pass":"..","vol":0.7,"gain":6}` → save to NVS, reply `ATOMCFG OK` (or `ATOMCFG ERR <reason>`)
- `ATOMCFG GET` → reply `ATOMCFG CFG {"ssid":"..","host":"..","ota":..,"vol":..}` (psk masked)
- `ATOMCFG REBOOT` → reply `ATOMCFG OK`, restart
Provisioning works at any time, including while WiFi is down (that's the point).

## Named chimes (canonical definitions — daemon and firmware keep identical tables)

| name | pattern (freq Hz / ms) | meaning |
|---|---|---|
| connect | 523/80, 0/30, 784/120 | device linked to daemon |
| complete | 784/90, 0/20, 1047/90, 0/20, 1319/140 | Claude task finished (Stop hook) |
| attention | 988/150, 0/80, 988/150, 0/80, 988/150 | Claude needs input (Notification hook) |
| error | 330/200, 0/40, 262/300 | failure |
| voice_on | 660/60, 0/20, 880/90 | streaming started |
| voice_off | 880/60, 0/20, 660/90 | streaming stopped |
| wipe | 880/60, 660/60, 440/90 | input cleared (triple press) |

## LED states

Claude-state semantics (daemon pushes `led` messages from Claude Code hook events:
`UserPromptSubmit`→working, `Stop`→ready, `Notification`→attention):

| state | LED | meaning |
|---|---|---|
| ready | green solid | connected, Claude idle / task done |
| working | blue breathing | Claude is processing |
| attention | yellow pulse | Claude needs input |
| error | red pulse | API error, WiFi/daemon disconnect |
| mic live | magenta solid | voice streaming (deliberately NOT red — red means error) |
| chime | white flash (300 ms) | chime playing |
| boot | orange pulse | WiFi connecting |
| provisioning needed | orange solid | no WiFi config in NVS |

Firmware owns boot/provision/disconnect/streaming states; the daemon owns
ready/working/attention/error via `led` messages (re-synced on every device hello).

## /event/{name} semantics

| event | chime (default) | LED |
|---|---|---|
| working | none | working (blue breathing) |
| complete | complete | ready (green) |
| attention | attention | attention (yellow pulse) |
| error | error | error (red pulse) |
