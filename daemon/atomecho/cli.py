"""atomecho CLI — run the daemon, provision the device, poke the API."""

import argparse
import json
import sys
import urllib.error
import urllib.request

from . import API_PORT, __version__


def _api_cfg() -> tuple[int, str]:
    try:
        from .config import Config
        c = Config.load()
        return c.network.api_port, c.network.api_token
    except Exception:
        return API_PORT, ""


def _api(method: str, path: str, body: dict | None = None):
    port, token = _api_cfg()
    url = f"http://127.0.0.1:{port}{path}"
    data = json.dumps(body).encode() if body is not None else None
    headers = {"Content-Type": "application/json", "X-AtomEcho": "1"}
    if token:
        headers["X-AtomEcho-Token"] = token
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        try:
            detail = e.read().decode()
        except Exception:
            detail = ""
        print(f"daemon returned {e.code} for {path}: {detail}", file=sys.stderr)
        sys.exit(1)
    except urllib.error.URLError as e:
        print(f"daemon not reachable at {url} ({e.reason}) — is `atomecho run` running?",
              file=sys.stderr)
        sys.exit(2)


def cmd_run(args):
    from .server import run_daemon
    run_daemon(verbose=args.verbose)


def cmd_status(args):
    print(json.dumps(_api("GET", "/status"), indent=2))


def cmd_voice(args):
    print(json.dumps(_api("POST", f"/voice/{args.action}")))


def cmd_chime(args):
    print(json.dumps(_api("POST", "/chime", {"name": args.name})))


def cmd_event(args):
    print(json.dumps(_api("POST", f"/event/{args.name}")))


def cmd_devices(args):
    import sounddevice as sd
    for i, d in enumerate(sd.query_devices()):
        io = []
        if d["max_input_channels"]:
            io.append(f"in:{d['max_input_channels']}")
        if d["max_output_channels"]:
            io.append(f"out:{d['max_output_channels']}")
        print(f"[{i:2d}] {d['name']}  ({', '.join(io)})")


def cmd_provision(args):
    from .provision import provision, read_config, find_port
    port = args.port or find_port()
    if not port:
        print("no serial port found — pass --port", file=sys.stderr)
        sys.exit(2)
    if args.read:
        cfg = read_config(port)
        if cfg is None:
            print("no response from device", file=sys.stderr)
            sys.exit(1)
        print(json.dumps(cfg, indent=2))
        return
    if not args.ssid:
        print("--ssid required (or use --read)", file=sys.stderr)
        sys.exit(2)
    settings = {"ssid": args.ssid}
    if args.psk is not None:
        settings["psk"] = args.psk
    if args.host:
        settings["host"] = args.host
    if args.token:
        settings["token"] = args.token
    elif not args.no_token:
        # default: pair the device with this machine's daemon token
        try:
            from .config import Config
            cfg = Config.load()
            cfg.save()  # persist the auto-generated token so the daemon uses the same one
            settings["token"] = cfg.network.device_token
        except Exception:
            pass
    if args.ota:
        settings["ota"] = True
    if args.ota_pass:
        settings["ota_pass"] = args.ota_pass
    if args.vol is not None:
        settings["vol"] = args.vol
    if args.gain is not None:
        settings["gain"] = args.gain
    ok = provision(port, settings, reboot=not args.no_reboot)
    sys.exit(0 if ok else 1)


def cmd_cleanup_audio(args):
    from .virtual_mic import VirtualMic
    ok = VirtualMic().unload_modules()
    print("virtual mic modules removed" if ok else "some modules could not be removed")


def cmd_hooks(args):
    from . import hooks
    if args.hooks_action == "install":
        added = hooks.install()
        print(f"hooks added: {added or 'none (already installed)'}")
    else:
        removed = hooks.uninstall()
        print(f"hooks removed: {removed or 'none found'}")


def cmd_service(args):
    if not sys.platform.startswith("linux"):
        print("service install is Linux (systemd) only for now — see README for "
              "macOS launchd / Windows Task Scheduler recipes", file=sys.stderr)
        sys.exit(2)
    from . import service
    if args.service_action == "install":
        print(service.install_linux())
    else:
        print(service.uninstall_linux())


def cmd_config(args):
    if args.set:
        patch: dict = {}
        for kv in args.set:
            key, sep, val = kv.partition("=")
            if "." not in key or not sep:
                print(f"bad --set '{kv}', want section.key=value "
                      f"(empty value allowed: section.key=)", file=sys.stderr)
                sys.exit(2)
            section, k = key.split(".", 1)
            v: object = val
            if val.lower() in ("true", "false"):
                v = val.lower() == "true"
            else:
                try:
                    v = int(val)
                except ValueError:
                    try:
                        v = float(val)
                    except ValueError:
                        pass
            patch.setdefault(section, {})[k] = v
        print(json.dumps(_api("PUT", "/config", patch), indent=2))
    else:
        print(json.dumps(_api("GET", "/config"), indent=2))


def main() -> None:
    ap = argparse.ArgumentParser(prog="atomecho",
                                 description="Atom Echo ↔ Claude Code bridge daemon")
    ap.add_argument("--version", action="version", version=__version__)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("run", help="run the daemon (foreground)")
    p.add_argument("-v", "--verbose", action="store_true")
    p.set_defaults(func=cmd_run)

    p = sub.add_parser("status", help="daemon + device status")
    p.set_defaults(func=cmd_status)

    p = sub.add_parser("voice", help="control voice streaming")
    p.add_argument("action", choices=["start", "stop", "toggle"])
    p.set_defaults(func=cmd_voice)

    p = sub.add_parser("chime", help="play a named chime on the device")
    p.add_argument("name")
    p.set_defaults(func=cmd_chime)

    p = sub.add_parser("event", help="fire an event (what Claude Code hooks call)")
    p.add_argument("name", help="complete | attention | error")
    p.set_defaults(func=cmd_event)

    p = sub.add_parser("devices", help="list audio devices")
    p.set_defaults(func=cmd_devices)

    p = sub.add_parser("provision", help="write WiFi/daemon config to the device over USB")
    p.add_argument("--port", help="serial port (auto-detected if omitted)")
    p.add_argument("--ssid")
    p.add_argument("--psk")
    p.add_argument("--host", help="static daemon host fallback (mDNS is the default path)")
    p.add_argument("--token", help="shared auth token (default: this machine's daemon token)")
    p.add_argument("--no-token", action="store_true", help="disable device<->daemon auth")
    p.add_argument("--ota", action="store_true", help="enable ArduinoOTA")
    p.add_argument("--ota-pass")
    p.add_argument("--vol", type=float, help="chime volume 0.0-1.0")
    p.add_argument("--gain", type=int, help="mic software gain 1-32")
    p.add_argument("--read", action="store_true", help="read current device config")
    p.add_argument("--no-reboot", action="store_true")
    p.set_defaults(func=cmd_provision)

    p = sub.add_parser("cleanup-audio", help="remove the atomecho virtual mic modules (Linux)")
    p.set_defaults(func=cmd_cleanup_audio)

    p = sub.add_parser("install-hooks", help="add Claude Code Stop/Notification hooks")
    p.set_defaults(func=cmd_hooks, hooks_action="install")
    p = sub.add_parser("uninstall-hooks", help="remove Claude Code hooks")
    p.set_defaults(func=cmd_hooks, hooks_action="uninstall")

    p = sub.add_parser("install-service", help="run daemon at login (systemd user unit)")
    p.set_defaults(func=cmd_service, service_action="install")
    p = sub.add_parser("uninstall-service", help="remove the login service")
    p.set_defaults(func=cmd_service, service_action="uninstall")

    p = sub.add_parser("config", help="get or set daemon config")
    p.add_argument("--set", action="append", metavar="section.key=value")
    p.set_defaults(func=cmd_config)

    args = ap.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()
