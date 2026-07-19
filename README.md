# Atom Echo Claude Link

Turn a **$15 M5Stack Atom Echo** into a wireless push-to-talk microphone and notification
speaker for **Claude Code**. Press the button on the little cube: Claude Code's voice mode
starts listening through the Echo's mic from anywhere in the room. When Claude finishes a task
or needs your input, the Echo chimes and its LED tells you what state Claude is in — green
ready, blue breathing while working, yellow when it needs you, red on errors.

```
┌────────────┐   WiFi / WebSocket   ┌──────────────┐   localhost API    ┌──────────────────┐
│ Atom Echo  │ ◄──────────────────► │ atomecho     │ ◄────────────────► │ VSCode extension │
│  firmware  │    ws://host:17845   │ daemon (py)  │  127.0.0.1:17846   │ + Claude hooks   │
└────────────┘                      └──────┬───────┘                    └──────────────────┘
   mic ▸ button ▸ speaker ▸ LED            ▼
                                    virtual microphone ("AtomEchoMic")
```

## What you get

- **Wireless mic** — the Echo's PDM mic streams 16 kHz PCM over WiFi into a virtual
  microphone on your machine. Select **AtomEchoMic** as your input (or let the daemon set it
  as default automatically while streaming) and Claude Code voice mode hears the room.
- **One-button voice mode** — press the Echo's button; the VSCode extension focuses the
  Claude Code terminal and sends **Ctrl+D** (voice mode toggle). Press again to stop.
  Long-press (1.5 s) sends **Escape** — interrupt Claude mid-flight from across the room.
- **Chimes** — Claude Code hooks ping the daemon: task complete, needs attention, errors.
  The Echo plays distinct chimes through its speaker.
- **Claude state LED** — green solid = ready · blue breathing = working · yellow pulse =
  needs input · red pulse = error/disconnected · **magenta = mic is LIVE** · orange = booting.
- **Cross-platform** — Linux (PipeWire/PulseAudio, fully automatic), macOS (BlackHole),
  Windows (VB-Cable). The trigger also works without VSCode via an optional OS-level
  keystroke fallback.

## Hardware

M5Stack **ATOM Echo** (ESP32-PICO-D4, SPM1423 PDM mic, NS4168 I2S speaker amp, SK6812 RGB
LED, one button). Nothing else. USB-C for flashing/provisioning; runs standalone on WiFi after.

## Quick start

### 1. Flash the firmware (once)

```bash
cd firmware
pio run -t upload --upload-port /dev/ttyUSB0     # PlatformIO CLI
```

### 2. Install the daemon

```bash
cd daemon
python3 -m venv .venv && .venv/bin/pip install -e '.[keystroke]'
```

Linux extras (Debian/Ubuntu): `sudo apt install pulseaudio-utils libportaudio2`
macOS: `brew install blackhole-2ch portaudio` · Windows: install [VB-Cable](https://vb-audio.com/Cable/).

### 3. Provision the device over USB

```bash
.venv/bin/atomecho provision --ssid "YourWiFi" --psk "secret" --host 192.168.1.50
```

`--host` is a fallback; normally the device finds the daemon via mDNS. Read back config with
`atomecho provision --read`.

### 4. Run the daemon

```bash
.venv/bin/atomecho run          # foreground
.venv/bin/atomecho install-service   # or: systemd user service, runs at login (Linux)
```

The daemon creates the virtual mic, advertises itself over mDNS, and waits. The Echo chimes
and goes green when it connects.

### 5. Wire up Claude Code + VSCode

```bash
.venv/bin/atomecho install-hooks     # adds Stop/Notification/UserPromptSubmit hooks
code --install-extension vscode-extension/atom-echo-claude-1.0.0.vsix
```

The extension auto-connects to the daemon (and can auto-start it — see settings), shows an
**Echo** status bar item, and reacts to button presses.

## Daily use

| you do | it does |
|---|---|
| press button | voice mode on: chime, LED magenta, Echo mic live, Claude Code dictation starts |
| press again | pause — mic off, dictation stops, transcribed text stays in the input |
| long-press (1.5 s) | **send** — dictation ends and the prompt is submitted to Claude |
| double-press | switch the button to your next VSCode window (raises it on screen too) |
| triple-press | **start over** — mic off, descending chime, the Claude input is wiped clean |
| Claude finishes | rising chime, LED green |
| Claude needs input | triple beep, LED yellow pulse |
| Claude working | LED blue breathing (silent) |

Multiple VSCode windows: the button always acts on your focused window (each window reports
focus to the daemon). Double-press cycles the target when you're across the room; focusing a
window by hand retakes the target naturally.

CLI equivalents: `atomecho voice toggle`, `atomecho chime complete`, `atomecho event attention`,
`atomecho status`.

## Configuration

Everything lives in `~/.config/atom-echo-claude/config.toml` (created on first run), editable
live via `atomecho config --set section.key=value`, `PUT /config`, or the VSCode command
**Atom Echo: Open Daemon Config**. Extension-side behavior (trigger action, command ids,
daemon autostart, status bar) is in VSCode settings under **Atom Echo**.

Key daemon options:

| option | default | meaning |
|---|---|---|
| `network.device_port` / `api_port` | 17845 / 17846 | WS port for the device (LAN) / localhost API |
| `network.advertise_ip` | auto | which IP mDNS advertises (auto skips VPN/docker adapters) |
| `audio.auto_virtual_mic` | true | Linux: create null-sink + AtomEchoMic source automatically |
| `audio.set_default_source` | true | make AtomEchoMic the default input while streaming |
| `chimes.volume` | 0.7 | device speaker volume 0–1 |
| `chimes.complete` / `attention` / `error` / `working` | mapped / silent | chime per event ("" = silent) |
| `trigger.keystroke_fallback` | false | OS-level Ctrl+D when no VSCode is connected (X11/mac/win) |

Device-side (`atomecho provision`): `--vol`, `--gain` (mic gain 1–32, default 6), `--ota`
`--ota-pass` (ArduinoOTA), `--host`.

## Remote VSCode — LAN, VPN, WAN (Android proot, laptops, anywhere)

The daemon runs on ONE machine (wherever the Echo's audio should land — usually your desktop).
Any number of VSCode instances, local or remote, connect to it as clients: they get button
triggers, window targeting, and status; Claude Code hooks fire chimes from any of them.

On the daemon machine:

```bash
atomecho config --set network.api_bind=0.0.0.0     # open the API beyond loopback
atomecho config --set network.api_token=           # leave empty: auto-generated on restart
systemctl --user restart atom-echo-claude
atomecho config | grep api_token                   # copy this token
```

On each remote VSCode (e.g. Android proot, another laptop) install the extension and set:

- `atomEcho.daemonUrl` → `http://<daemon-host>:17846`
- `atomEcho.apiToken` → the token from above
- `atomEcho.autoStartDaemon` → `false` (the daemon lives elsewhere)

**WAN**: don't port-forward this. Two good options:

1. **Tailscale (recommended)** — both machines on your tailnet; use the daemon's Tailscale IP
   in `daemonUrl` (`http://100.x.y.z:17846`). Zero extra config, encrypted, works from
   anywhere including the Android device.
2. **SSH tunnel** — `ssh -N -L 17846:127.0.0.1:17846 you@daemon-host`, then keep
   `daemonUrl` at `http://127.0.0.1:17846`. With a tunnel you can even leave
   `api_bind` on loopback.

Notes for the Android/proot case: the button trigger, window targeting, chimes, and hook
events all work remotely. Claude Code's dictation *captures audio on the machine VSCode runs
on* — the Echo's mic feeds the virtual microphone on the **daemon** machine. So remote
instances get full push-to-talk control; the wireless-mic audio itself is consumed by
dictation running on the daemon host (or by anything else recording from AtomEchoMic there).
Bridging the virtual mic's audio across hosts is possible with PipeWire network sources /
RTP but is out of scope here.

The device itself always needs LAN reach to the daemon's port 17845 (it's a WiFi client on
your 2.4 GHz network; set/change its network + daemon IP via **Atom Echo: Provision Device**
over USB, or `atomecho provision`).

## Custom key mappings — use it with ANY software (standalone mode)

The daemon works without VSCode entirely: each gesture can fire an arbitrary key combo at
the OS level (xdotool on Linux X11/XWayland, pynput on macOS/Windows/X11). Configure in
`config.toml` (or **Atom Echo: Daemon Settings** from VSCode, or `atomecho config --set`):

```toml
[actions]
mode = "auto"          # auto: combos fire only when no VSCode client is connected
                       # keystroke: ALWAYS fire combos (VSCode gets status only)
                       # vscode: never fire combos
press = "ctrl+d"
doublepress = ""       # empty = no action
triplepress = "ctrl+a BackSpace"
longpress = "Return"
press_toggles_mic = true   # press still starts/pauses the wireless mic stream
```

Combo syntax is xdotool-style: `+` chords keys, spaces run chords in sequence —
`"ctrl+shift+p"`, `"ctrl+a BackSpace"`, `"F13"`. Set `mode = "keystroke"` and map whatever
your DAW/OBS/stream deck software listens for; the Echo mic still lands in AtomEchoMic.

## How it works

- **Firmware** (`firmware/`, PlatformIO/Arduino): streams 20 ms 640-byte s16le PCM frames
  over WebSocket. A dedicated FreeRTOS task owns I2S because the mic (PDM, CLK=G33) and
  speaker (LRCK=G33) share a pin — chimes mid-stream pause the mic, play, resume seamlessly.
  A one-pole DC-blocking filter kills the SPM1423's ~7000 LSB offset before software gain.
  Finds the daemon via mDNS (`_atomecho-claude._tcp`), preferring same-subnet answers, and
  alternates with the provisioned static host so a stale answer can't wedge it.
- **Daemon** (`daemon/`, Python): aiohttp WebSocket server for the device (LAN) + localhost
  REST/WS API for clients. Plays received PCM into a PipeWire/Pulse null sink exposed as the
  **AtomEchoMic** source (deterministically re-routes its own stream — stream-restore rules
  can't hijack it). Zeroconf-advertises only a physical-LAN IP (VPN/docker adapters excluded).
- **Extension** (`vscode-extension/`, TypeScript): WebSocket client of the daemon; on button
  events focuses the Claude Code terminal and injects the voice-mode keystroke; status bar
  shows daemon/device/streaming state.
- Full message contract: [docs/PROTOCOL.md](docs/PROTOCOL.md).

## Troubleshooting

- **Device never connects** — check `atomecho status`; watch the device boot log:
  `pio device monitor -b 115200`. If mDNS resolves the wrong IP (VPN/docker), set
  `network.advertise_ip` or rely on the `--host` fallback (it alternates automatically).
- **VPN eats LAN replies (asymmetric routing)** — if a VPN advertises a route covering your
  own LAN subnet, replies to the device leave via the tunnel and the WS handshake never
  completes. Diagnose with `ip route get <device-ip>` (should say your LAN interface). Fix:
  `sudo ip rule add to <your-lan-subnet> priority 5000 lookup main` (this repo installs
  `atom-echo-lanfix.service` on the dev machine for persistence), or stop advertising your
  own subnet from the VPN node.
- **Mic is silent** — `atomecho status` → `audio_rx.frames` should climb while streaming.
  If frames flow but recordings are silent, check the daemon's stream landed on
  `atomecho_sink`: `pactl list sink-inputs` (the daemon force-moves its own stream; a manual
  `pactl move-sink-input <id> atomecho_sink` proves the path).
- **No chimes** — `atomecho chime complete` should play immediately. Check `chimes.enabled`,
  device connectivity, and volume (`atomecho provision --vol 1.0` for max).
- **Ctrl+D lands nowhere** — the extension needs a terminal named like "claude" (Claude Code
  terminal mode) or a configured `atomEcho.trigger.commandId`. Watch **Atom Echo: Show Logs**.
- Daemon log: `~/.local/state/atom-echo-claude/daemon.log`.

## Security notes

- **Device pairing**: the daemon auto-generates a shared token on first run;
  `atomecho provision` writes it to the device. A LAN peer without the token can neither
  impersonate the device (hello rejected) nor start the mic by spoofing mDNS (the device
  ignores `start_stream` from an unauthenticated daemon). `--no-token` disables this.
- **CSRF**: all state-changing local API calls require the `X-AtomEcho: 1` header, so a web
  page you visit cannot poke `http://127.0.0.1:17846` into turning on your mic.
- The API port binds to 127.0.0.1 only; the device port (17845) listens on the LAN — run it
  on a trusted network regardless (audio frames are not encrypted in v1).
- Sensitive VSCode settings (`daemonCommand`, `daemonUrl`, `autoStartDaemon`) are
  machine-scoped: a cloned repo's workspace settings cannot make the extension execute
  arbitrary commands.
- Hook commands time out after 2 s and never block Claude Code when the daemon is down.

## License

MIT
