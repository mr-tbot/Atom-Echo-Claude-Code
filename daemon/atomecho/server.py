"""Daemon core: device WebSocket server, local HTTP/WS API, mDNS advertisement.

Two listeners:
  - device port (default 17845) on 0.0.0.0 — the Atom Echo connects here (LAN)
  - API port (default 17846) on 127.0.0.1 — VSCode extension, Claude Code hooks, CLI

Streaming is daemon-authoritative: the device only reports button presses; this
daemon decides when the mic runs (see docs/PROTOCOL.md).
"""

import asyncio
import json
import logging
import os
import signal
import socket
import time

from aiohttp import web, WSMsgType

from . import PROTO_VERSION, MDNS_SERVICE, __version__
from .audio_out import AudioOut
from .chimes import CHIMES, EVENT_CHIMES, EVENT_LED
from .config import Config
from .virtual_mic import VirtualMic

log = logging.getLogger("atomecho.server")

DEVICE_STALE_S = 25
PING_INTERVAL_S = 10


def lan_ip() -> str:
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("8.8.8.8", 80))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


# VPN/virtual adapters must not win the mDNS advertisement — the device lives on
# the physical LAN and cannot reach tunnel IPs.
VIRTUAL_IF_PREFIXES = ("tun", "tap", "tailscale", "docker", "veth", "br-", "wg",
                       "zt", "lo", "vmnet", "utun", "virbr")


def advertise_ips(override: str = "") -> list[str]:
    """Best-ranked physical-LAN IP only: ESP32 mDNS resolvers don't reliably
    surface every A record, so advertising VPN/docker IPs can win by accident."""
    if override:
        return [override]
    ips: list[tuple[int, str]] = []
    default = lan_ip()
    try:
        import ifaddr  # zeroconf dependency, always present
        for adapter in ifaddr.get_adapters():
            name = (adapter.nice_name or adapter.name or "").lower()
            virtual = any(name.startswith(p) or f" {p}" in name for p in VIRTUAL_IF_PREFIXES)
            for ip in adapter.ips:
                if not ip.is_IPv4 or str(ip.ip).startswith("127."):
                    continue
                rank = (2 if virtual else 0) + (0 if str(ip.ip) == default and not virtual else 1)
                ips.append((rank, str(ip.ip)))
    except Exception:
        pass
    if not ips:
        return [default]
    ips.sort()
    return [ips[0][1]]


class Daemon:
    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.device_ws: web.WebSocketResponse | None = None
        self.device_info: dict = {}
        self.device_last_seen: float = 0.0
        self.streaming = False
        self.claude_state = "ready"  # ready | working | attention | error (LED semantics)
        self.frames_rx = 0
        self.bytes_rx = 0
        self.clients: set[web.WebSocketResponse] = set()
        # ws -> (focused, last_focus_change_ts): lets the button trigger exactly ONE window
        self.client_focus: dict[web.WebSocketResponse, tuple[bool, float]] = {}
        self.client_names: dict[web.WebSocketResponse, str] = {}
        # double-press override: triggers go here until a real focus change supersedes it
        self.manual_target: web.WebSocketResponse | None = None
        self.vmic = VirtualMic(cfg.audio.mic_name, cfg.audio.set_default_source)
        self.audio: AudioOut | None = None
        self._zc = None
        self._zc_info = None
        self._stop = asyncio.Event()

    # ---------------- lifecycle ----------------

    async def _peer_instance_healthy(self) -> bool:
        """Is another atomecho daemon already serving the API port?"""
        try:
            import aiohttp
            async with aiohttp.ClientSession() as s:
                async with s.get(
                    f"http://127.0.0.1:{self.cfg.network.api_port}/status",
                    timeout=aiohttp.ClientTimeout(total=2)) as r:
                    body = await r.json()
                    return r.status == 200 and "proto" in body
        except Exception:
            return False

    async def run(self) -> None:
        loop = asyncio.get_running_loop()
        device_app = web.Application()
        device_app.router.add_get("/device", self.handle_device)
        # CSRF guard: browsers can fire simple POSTs at localhost; a custom header
        # forces a CORS preflight we never answer. CLI/extension always send it.
        # When an api_token is configured (remote access), every request must also
        # carry it — the API may be reachable from the LAN/VPN then.
        @web.middleware
        async def csrf_mw(request, handler):
            if request.method in ("POST", "PUT") and request.headers.get("X-AtomEcho") != "1":
                return web.json_response(
                    {"ok": False, "error": "missing X-AtomEcho header"}, status=403)
            token = self.cfg.network.api_token
            if token:
                import hmac
                got = request.headers.get("X-AtomEcho-Token", "")
                if not hmac.compare_digest(got, token):
                    return web.json_response(
                        {"ok": False, "error": "bad or missing X-AtomEcho-Token"}, status=401)
            return await handler(request)
        api_app = web.Application(middlewares=[csrf_mw])
        api_app.router.add_get("/status", self.handle_status)
        api_app.router.add_get("/ws", self.handle_client_ws)
        api_app.router.add_post("/voice/{action}", self.handle_voice)
        api_app.router.add_post("/event/{name}", self.handle_event)
        api_app.router.add_post("/chime", self.handle_chime)
        api_app.router.add_post("/test/button", self.handle_test_button)
        api_app.router.add_post("/provision", self.handle_provision)
        api_app.router.add_get("/config", self.handle_config_get)
        api_app.router.add_put("/config", self.handle_config_put)

        device_runner = web.AppRunner(device_app)
        api_runner = web.AppRunner(api_app)
        await device_runner.setup()
        await api_runner.setup()
        # Bind ports BEFORE touching any audio/pactl state. A duplicate daemon
        # (systemd + extension autostart racing) must fail fast and side-effect
        # free — a crash-looping twin that mutates the default source kills
        # dictation mid-sentence for the instance that actually works.
        while True:
            try:
                await web.TCPSite(device_runner, "0.0.0.0", self.cfg.network.device_port).start()
                await web.TCPSite(api_runner, self.cfg.network.api_bind,
                                  self.cfg.network.api_port).start()
                break
            except OSError as e:
                if await self._peer_instance_healthy():
                    if os.environ.get("ATOMECHO_SUPERVISED"):
                        # systemd copy: stand by and take over when the other
                        # instance (e.g. a VSCode-spawned one) goes away
                        if not getattr(self, "_standby_logged", False):
                            self._standby_logged = True
                            log.info("another instance is serving — standing by (supervised)")
                        await asyncio.sleep(15)
                        continue
                    log.info("another atomecho daemon is already serving — exiting quietly")
                    await device_runner.cleanup()
                    await api_runner.cleanup()
                    return
                log.warning("ports busy (%s) but no healthy instance — retrying in 5 s", e)
                await asyncio.sleep(5)
        log.info("device WS on 0.0.0.0:%d/device, API on %s:%d%s",
                 self.cfg.network.device_port, self.cfg.network.api_bind,
                 self.cfg.network.api_port,
                 " (token auth)" if self.cfg.network.api_token else "")

        if self.cfg.audio.auto_virtual_mic:
            await loop.run_in_executor(None, self.vmic.setup)
            if not self.vmic.ok:
                log.warning("virtual mic not ready: %s", self.vmic.detail)
            # a previous crash may have left our virtual mic as the default input
            await loop.run_in_executor(None, self.vmic.restore_default_source)
        out_dev = self.cfg.audio.output_device or self.vmic.playback_device()
        self.audio = AudioOut(out_dev, self.cfg.audio.buffer_ms)

        if self.cfg.network.mdns:
            # zeroconf's sync registration can block for seconds — keep it off the loop
            await asyncio.get_running_loop().run_in_executor(None, self._register_mdns)

        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, self._stop.set)
            except NotImplementedError:
                pass  # Windows

        ping_task = asyncio.create_task(self._ping_loop())
        try:
            await self._stop.wait()
        finally:
            ping_task.cancel()

            async def _cleanup():
                if self.streaming:
                    await self.stop_voice()
                if self.device_ws is not None:
                    await self.device_ws.close()
                loop2 = asyncio.get_running_loop()
                # zeroconf close + pactl are blocking and have hung shutdowns before
                await loop2.run_in_executor(None, self._unregister_mdns)
                await loop2.run_in_executor(None, self.vmic.teardown)
                await device_runner.cleanup()
                await api_runner.cleanup()

            try:
                await asyncio.wait_for(_cleanup(), timeout=8)
                log.info("daemon stopped")
            except (asyncio.TimeoutError, Exception) as e:  # noqa: BLE001
                log.warning("shutdown cleanup incomplete (%r) — exiting anyway", e)

    def _register_mdns(self) -> None:
        try:
            from zeroconf import Zeroconf, ServiceInfo
            ips = advertise_ips(self.cfg.network.advertise_ip)
            self._zc = Zeroconf()
            self._zc_info = ServiceInfo(
                MDNS_SERVICE,
                f"Atom Echo Claude Daemon.{MDNS_SERVICE}",
                addresses=[socket.inet_aton(ip) for ip in ips],
                port=self.cfg.network.device_port,
                properties={"proto": str(PROTO_VERSION), "version": __version__},
            )
            self._zc.register_service(self._zc_info)
            log.info("mDNS registered: %s -> %s:%d", MDNS_SERVICE, ips,
                     self.cfg.network.device_port)
        except Exception as e:
            log.warning("mDNS registration failed: %r", e)

    def _unregister_mdns(self) -> None:
        if self._zc and self._zc_info:
            try:
                self._zc.unregister_service(self._zc_info)
                self._zc.close()
            except Exception:
                pass

    async def _ping_loop(self) -> None:
        while True:
            await asyncio.sleep(PING_INTERVAL_S)
            ws = self.device_ws
            if ws is None or ws.closed:
                continue
            try:
                await ws.send_json({"t": "ping", "ts": int(time.time() * 1000)})
            except Exception:
                pass
            if self.device_last_seen and time.time() - self.device_last_seen > DEVICE_STALE_S:
                log.warning("device stale (%.0fs) — closing", time.time() - self.device_last_seen)
                await ws.close()

    # ---------------- device side ----------------

    async def handle_device(self, request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse(heartbeat=15)
        await ws.prepare(request)
        if self.device_ws is not None and not self.device_ws.closed:
            log.info("new device connection replaces old one")
            await self.device_ws.close()
        self.device_ws = ws
        self.device_last_seen = time.time()
        peer = request.remote
        log.info("device connected from %s", peer)

        try:
            async for msg in ws:
                self.device_last_seen = time.time()
                if msg.type == WSMsgType.BINARY:
                    self.frames_rx += 1
                    self.bytes_rx += len(msg.data)
                    if self.streaming and self.audio:
                        self.audio.write(msg.data)
                elif msg.type == WSMsgType.TEXT:
                    await self._device_message(ws, msg.data)
                elif msg.type == WSMsgType.ERROR:
                    break
        finally:
            if self.device_ws is ws:
                self.device_ws = None
                self.device_info = {}
                if self.streaming:
                    await self.stop_voice(device_gone=True)
                await self.broadcast({"t": "device", "connected": False, "mac": ""})
                log.info("device disconnected (%s)", peer)
        return ws

    async def _device_message(self, ws: web.WebSocketResponse, raw: str) -> None:
        try:
            m = json.loads(raw)
        except json.JSONDecodeError:
            return
        if not isinstance(m, dict):
            return  # hostile/garbage text frame must not kill the connection
        t = m.get("t")
        if t == "hello":
            expected = self.cfg.network.device_token
            if expected and m.get("token") != expected:
                log.warning("device hello with bad/missing token from %s — rejecting",
                            self.device_info.get("mac") or "unknown")
                await ws.close(code=4401, message=b"bad token")
                return
            self.device_info = {
                "mac": m.get("mac", ""), "fw": m.get("fw", ""), "proto": m.get("proto", 0)
            }
            log.info("device hello: %s", self.device_info)
            if m.get("proto") != PROTO_VERSION:
                log.warning("device proto %s != daemon proto %d", m.get("proto"), PROTO_VERSION)
            # prove ourselves to the device — it won't honor start_stream otherwise
            await self.send_device({"t": "auth", "token": expected})
            if self.cfg.chimes.enabled and self.cfg.chimes.connect_chime:
                await self.send_device({"t": "chime", "name": "connect"})
            # sync the LED to the current Claude state on (re)connect
            await self.send_device({"t": "led", "state": self.claude_state})
            await self.broadcast({"t": "device", "connected": True, "mac": self.device_info["mac"]})
        elif t == "button":
            await self._on_button(m.get("event", "press"))
        elif t == "state":
            self.device_info["rssi"] = m.get("rssi")
            self.device_info["heap"] = m.get("heap")
            # reconcile: never let the device stream when the daemon thinks it shouldn't
            if m.get("streaming") and not self.streaming:
                await self.send_device({"t": "stop_stream"})
        elif t == "pong":
            pass

    def _pick_trigger_client(self) -> web.WebSocketResponse | None:
        """One window only: manual override first, else the focused window, else
        the most recently focused."""
        if self.manual_target is not None and self.manual_target in self.clients:
            return self.manual_target
        best, best_key = None, (-1, -1.0)
        for c in self.clients:
            focused, ts = self.client_focus.get(c, (False, 0.0))
            key = (1 if focused else 0, ts)
            if key > best_key:
                best, best_key = c, key
        return best

    async def _send_trigger(self, event: str) -> web.WebSocketResponse | None:
        target = self._pick_trigger_client()
        if target is not None:
            try:
                await target.send_json({"t": "trigger", "event": event})
                log.info("trigger '%s' -> %s (1 of %d client(s))", event,
                         self.client_names.get(target, "?"), len(self.clients))
            except Exception:
                target = None
        return target

    async def _cycle_window(self) -> None:
        """Double press: retarget triggers to the next VSCode window and raise it."""
        ordered = sorted(self.clients, key=lambda c: (self.client_names.get(c, ""), id(c)))
        if not ordered:
            return
        current = self._pick_trigger_client()
        idx = (ordered.index(current) + 1) % len(ordered) if current in ordered else 0
        self.manual_target = ordered[idx]
        name = self.client_names.get(self.manual_target, "")
        log.info("window cycle -> %s", name or "(unnamed)")
        await self.broadcast({"t": "window", "name": name})
        if self.cfg.trigger.raise_window and name:
            from .wm import raise_vscode_window
            await asyncio.get_running_loop().run_in_executor(None, raise_vscode_window, name)

    async def _send_prompt(self) -> None:
        """Long press: stop dictation (extension side), then press Enter to submit."""
        # trigger goes out FIRST so the extension still sees streaming=true and
        # knows to stop dictation before we submit
        await self._send_trigger("longpress")
        if self.streaming:
            await self.stop_voice()
        if self.cfg.trigger.send_enter:
            await asyncio.sleep(self.cfg.trigger.send_delay_ms / 1000)
            target = self._pick_trigger_client()
            name = self.client_names.get(target, "") if target else ""
            from .wm import raise_vscode_window, press_enter
            loop = asyncio.get_running_loop()
            if self.cfg.trigger.raise_window and name:
                await loop.run_in_executor(None, raise_vscode_window, name)
                await asyncio.sleep(0.15)
            await loop.run_in_executor(None, press_enter)

    async def _wipe_input(self) -> None:
        """Triple press: stop the mic and clear the Claude input to start over."""
        # trigger first — the extension stops dictation while it still sees streaming=true
        await self._send_trigger("triplepress")
        if self.streaming:
            await self.stop_voice()
        if self.cfg.chimes.enabled:
            await self.send_device({"t": "chime", "name": "wipe"})
        if not self.cfg.trigger.clear_input:
            return
        # wait for the dictation transcript to finalize, or it re-fills the input after the wipe
        await asyncio.sleep(self.cfg.trigger.send_delay_ms / 1000)
        target = self._pick_trigger_client()
        name = self.client_names.get(target, "") if target else ""
        from .wm import raise_vscode_window, clear_input
        loop = asyncio.get_running_loop()
        if self.cfg.trigger.raise_window and name:
            await loop.run_in_executor(None, raise_vscode_window, name)
            await asyncio.sleep(0.15)
        await loop.run_in_executor(None, clear_input)

    def _keystroke_mode(self) -> bool:
        """True when gestures should fire the user-defined key combos instead of
        the VSCode extension flow — standalone use with any software."""
        mode = self.cfg.actions.mode
        if mode == "keystroke":
            return True
        if mode == "vscode":
            return False
        return not self.clients  # auto

    async def _run_action_combo(self, event: str) -> None:
        combo = getattr(self.cfg.actions, event, "")
        if event == "press" and self.cfg.actions.press_toggles_mic:
            if self.streaming:
                await self.stop_voice()
            else:
                await self.start_voice()
        elif event in ("longpress", "triplepress") and self.streaming:
            await self.stop_voice()
        if combo:
            from .wm import send_combo
            await asyncio.get_running_loop().run_in_executor(None, send_combo, combo)
            log.info("action combo for %s: %s", event, combo)

    async def _on_button(self, event: str) -> None:
        log.info("button: %s", event)
        await self.broadcast({"t": "button", "event": event})
        if self._keystroke_mode():
            await self._run_action_combo(event)
            return
        if event == "press":
            await self._send_trigger("press")
            if self.streaming:
                await self.stop_voice()   # pause: mic off, prompt text stays put
            else:
                await self.start_voice()
        elif event == "longpress":
            await self._send_prompt()
        elif event == "doublepress":
            await self._cycle_window()
        elif event == "triplepress":
            await self._wipe_input()

    async def send_device(self, obj: dict) -> bool:
        ws = self.device_ws
        if ws is None or ws.closed:
            return False
        try:
            await ws.send_json(obj)
            return True
        except Exception as e:
            log.warning("device send failed: %s", e)
            return False

    # ---------------- voice control ----------------

    async def start_voice(self) -> bool:
        if self.streaming:
            return True
        if self.device_ws is None or self.device_ws.closed:
            log.warning("start_voice: no device connected")
            return False
        if self.cfg.chimes.enabled and self.cfg.chimes.voice_feedback:
            await self.send_device({"t": "chime", "name": "voice_on"})
        loop = asyncio.get_running_loop()
        audio_ok = False
        if self.audio:
            # PortAudio open + pactl are blocking — keep them off the event loop
            audio_ok = await loop.run_in_executor(None, self.audio.start)
            if audio_ok:
                await loop.run_in_executor(None, self.vmic.route_own_stream)
        if not audio_ok:
            log.warning("voice starting WITHOUT mic bridge: %s",
                        self.audio.error if self.audio else "no audio backend")
        await self.send_device({"t": "start_stream"})
        await loop.run_in_executor(None, self.vmic.make_default_source)
        self.streaming = True
        await self.broadcast({"t": "stream", "on": True})
        log.info("voice streaming ON (mic bridge %s)", "ok" if audio_ok else "DOWN")
        return True

    async def stop_voice(self, device_gone: bool = False) -> bool:
        if not self.streaming:
            return True
        self.streaming = False
        if not device_gone:
            await self.send_device({"t": "stop_stream"})
            if self.cfg.chimes.enabled and self.cfg.chimes.voice_feedback:
                await self.send_device({"t": "chime", "name": "voice_off"})
        loop = asyncio.get_running_loop()
        if self.audio:
            await loop.run_in_executor(None, self.audio.stop)
        await loop.run_in_executor(None, self.vmic.restore_default_source)
        await self.broadcast({"t": "stream", "on": False})
        log.info("voice streaming OFF")
        return True

    # ---------------- client side ----------------

    async def broadcast(self, obj: dict) -> None:
        dead = []
        for c in list(self.clients):  # snapshot: sends await, clients may connect meanwhile
            try:
                await c.send_json(obj)
            except Exception:
                dead.append(c)
        for c in dead:
            self.clients.discard(c)

    async def handle_client_ws(self, request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse(heartbeat=20)
        await ws.prepare(request)
        self.clients.add(ws)
        log.info("client connected (%d total)", len(self.clients))
        await ws.send_json({"t": "device", "connected": self.device_connected(),
                            "mac": self.device_info.get("mac", "")})
        await ws.send_json({"t": "stream", "on": self.streaming})
        try:
            async for msg in ws:
                if msg.type == WSMsgType.TEXT:
                    try:
                        m = json.loads(msg.data)
                    except json.JSONDecodeError:
                        continue
                    if isinstance(m, dict) and m.get("t") == "focus":
                        self.client_focus[ws] = (bool(m.get("focused")), time.time())
                        # a real focus change supersedes a double-press override
                        if m.get("focused") and self.manual_target not in (None, ws):
                            self.manual_target = None
                    elif isinstance(m, dict) and m.get("t") == "client_hello":
                        self.client_names[ws] = str(m.get("name", ""))[:120]
                elif msg.type in (WSMsgType.ERROR, WSMsgType.CLOSE):
                    break
        finally:
            self.clients.discard(ws)
            self.client_focus.pop(ws, None)
            self.client_names.pop(ws, None)
            if self.manual_target is ws:
                self.manual_target = None
            log.info("client disconnected (%d left)", len(self.clients))
        return ws

    def device_connected(self) -> bool:
        return self.device_ws is not None and not self.device_ws.closed

    # ---------------- HTTP API ----------------

    async def handle_status(self, _: web.Request) -> web.Response:
        return web.json_response({
            "proto": PROTO_VERSION,
            "version": __version__,
            "device": {
                "connected": self.device_connected(),
                **{k: self.device_info.get(k) for k in ("mac", "fw", "rssi", "heap")},
            },
            "streaming": self.streaming,
            "claude_state": self.claude_state,
            "audio_rx": {"frames": self.frames_rx, "bytes": self.bytes_rx},
            "virtual_mic": {"ok": self.vmic.ok, "name": self.cfg.audio.mic_name,
                            "detail": self.vmic.detail},
            "clients": len(self.clients),
        })

    async def handle_voice(self, request: web.Request) -> web.Response:
        action = request.match_info["action"]
        if action == "start":
            ok = await self.start_voice()
        elif action == "stop":
            ok = await self.stop_voice()
        elif action == "toggle":
            ok = await (self.stop_voice() if self.streaming else self.start_voice())
        else:
            return web.json_response({"ok": False, "error": "unknown action"}, status=400)
        return web.json_response({"ok": ok, "streaming": self.streaming})

    async def handle_event(self, request: web.Request) -> web.Response:
        name = request.match_info["name"]
        chime = None
        if name in EVENT_CHIMES:
            chime = getattr(self.cfg.chimes, name, None) or None
        elif name in CHIMES:
            chime = name
        played = False
        if chime and chime in CHIMES and self.cfg.chimes.enabled:
            played = await self.send_device({"t": "chime", "name": chime})
        if name in EVENT_LED:
            self.claude_state = EVENT_LED[name]
            await self.send_device({"t": "led", "state": self.claude_state})
        await self.broadcast({"t": "event_played", "name": name})
        return web.json_response({"ok": True, "event": name, "chime": chime,
                                  "played": played, "claude_state": self.claude_state})

    async def handle_chime(self, request: web.Request) -> web.Response:
        try:
            body = await request.json()
        except json.JSONDecodeError:
            return web.json_response({"ok": False, "error": "bad json"}, status=400)
        if "name" in body:
            if body["name"] not in CHIMES:
                return web.json_response({"ok": False, "error": "unknown chime"}, status=400)
            sent = await self.send_device({"t": "chime", "name": body["name"]})
        elif "notes" in body:
            notes = [{"f": int(n.get("f", 0)), "ms": int(n.get("ms", 0))}
                     for n in body["notes"]][:32]
            sent = await self.send_device({
                "t": "tone", "notes": notes,
                "vol": float(body.get("vol", self.cfg.chimes.volume)),
            })
        else:
            return web.json_response({"ok": False, "error": "need name or notes"}, status=400)
        return web.json_response({"ok": sent})

    async def handle_test_button(self, request: web.Request) -> web.Response:
        """Simulate a device button press — full pipeline (stream toggle + client
        broadcast) without touching the hardware. For testing/automation."""
        try:
            body = await request.json()
        except json.JSONDecodeError:
            body = {}
        event = body.get("event", "press")
        if event not in ("press", "longpress", "doublepress", "triplepress"):
            return web.json_response(
                {"ok": False, "error": "event must be press|longpress|doublepress|triplepress"},
                status=400)
        await self._on_button(event)
        return web.json_response({"ok": True, "event": event, "streaming": self.streaming})

    async def handle_provision(self, request: web.Request) -> web.Response:
        """Provision the USB-connected device from any client (incl. remote VSCode).
        Body: {"read":true} or {"ssid","psk","host","token","vol","gain","ota","ota_pass"}.
        Note: opening the serial port resets the device; it reconnects in ~10 s."""
        try:
            body = await request.json()
        except json.JSONDecodeError:
            return web.json_response({"ok": False, "error": "bad json"}, status=400)
        from .provision import provision, read_config, find_port
        loop = asyncio.get_running_loop()
        port = body.get("port") or await loop.run_in_executor(None, find_port)
        if not port:
            return web.json_response(
                {"ok": False, "error": "no serial port found — is the device on USB?"},
                status=404)
        if body.get("read"):
            cfg = await loop.run_in_executor(None, read_config, port)
            return web.json_response({"ok": cfg is not None, "port": port, "config": cfg})
        allowed = ("ssid", "psk", "host", "token", "vol", "gain", "ota", "ota_pass")
        settings = {k: body[k] for k in allowed if k in body}
        if "token" not in settings and not body.get("no_token"):
            settings["token"] = self.cfg.network.device_token  # pair with this daemon
        if not settings.get("ssid") and "ssid" in settings:
            return web.json_response({"ok": False, "error": "ssid empty"}, status=400)
        ok = await loop.run_in_executor(
            None, lambda: provision(port, settings, reboot=True, verbose=False))
        return web.json_response({"ok": ok, "port": port,
                                  "keys_written": sorted(settings.keys())})

    async def handle_config_get(self, _: web.Request) -> web.Response:
        return web.json_response(self.cfg.to_dict())

    async def handle_config_put(self, request: web.Request) -> web.Response:
        try:
            patch = await request.json()
        except json.JSONDecodeError:
            return web.json_response({"ok": False, "error": "bad json"}, status=400)
        restart_needed = [s for s in ("network", "audio") if s in patch]
        self.cfg.merge(patch)
        self.cfg.save()
        return web.json_response({"ok": True, "restart_required": restart_needed,
                                  "config": self.cfg.to_dict()})


def run_daemon(verbose: bool = False) -> None:
    from .log import setup
    setup(verbose)
    cfg = Config.load()
    cfg.save()  # materialize defaults for discoverability
    daemon = Daemon(cfg)
    try:
        asyncio.run(daemon.run())
    except KeyboardInterrupt:
        pass
    finally:
        # zeroconf/portaudio can leave non-daemon threads behind that would keep
        # the process alive forever after a SIGTERM — exit is exit
        logging.shutdown()
        os._exit(0)
