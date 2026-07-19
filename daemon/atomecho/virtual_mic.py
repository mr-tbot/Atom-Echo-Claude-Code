"""Virtual microphone plumbing.

Linux (PipeWire/PulseAudio): auto-creates a null sink + remapped source via pactl.
The daemon plays device audio into the sink; apps record from the remapped source
("AtomEchoMic"). Optionally sets it as the default input while streaming.

macOS: detects BlackHole (https://existential.audio/blackhole/) — install it once,
the daemon plays into it and you pick "BlackHole 2ch" as the mic.

Windows: detects VB-Cable (https://vb-audio.com/Cable/) — daemon plays into
"CABLE Input", apps record "CABLE Output".
"""

import logging
import shutil
import subprocess
import sys

log = logging.getLogger("atomecho.vmic")

SINK_NAME = "atomecho_sink"


class VirtualMic:
    def __init__(self, mic_name: str = "AtomEchoMic", set_default: bool = True):
        self.mic_name = mic_name
        self.set_default = set_default
        self.platform = sys.platform
        self.ok = False
        self.detail = ""
        self._module_ids: list[str] = []
        self._prev_default_source: str | None = None

    # ---------- lifecycle ----------

    def setup(self) -> bool:
        if self.platform.startswith("linux"):
            return self._setup_linux()
        if self.platform == "darwin":
            return self._detect_named_device("BlackHole", "install BlackHole: brew install blackhole-2ch")
        if self.platform.startswith("win"):
            return self._detect_named_device("CABLE Input", "install VB-Cable: https://vb-audio.com/Cable/")
        self.detail = f"unsupported platform {self.platform}"
        return False

    def teardown(self) -> None:
        """Restore the default source but deliberately KEEP the virtual mic
        loaded: apps keep their device selection across daemon restarts, and the
        reuse-on-restart path can't track module ids reliably anyway. Explicit
        removal: `atomecho cleanup-audio`."""
        self.restore_default_source()

    def unload_modules(self) -> bool:
        """Explicitly remove the atomecho null-sink/remap-source modules."""
        if not self.platform.startswith("linux"):
            return True
        listing = self._pactl("list", "short", "modules") or ""
        ok = True
        for line in listing.splitlines():
            parts = line.split("\t")
            if len(parts) >= 3 and ("atomecho_sink" in parts[2] or "atomecho_mic" in parts[2]):
                if self._pactl("unload-module", parts[0]) is None:
                    ok = False
        return ok

    # ---------- linux ----------

    def _pactl(self, *args: str) -> str | None:
        try:
            out = subprocess.run(
                ["pactl", *args], capture_output=True, text=True, timeout=5
            )
            if out.returncode != 0:
                log.warning("pactl %s failed: %s", " ".join(args), out.stderr.strip())
                return None
            return out.stdout.strip()
        except (OSError, subprocess.TimeoutExpired) as e:
            log.warning("pactl %s error: %s", " ".join(args), e)
            return None

    def _setup_linux(self) -> bool:
        if not shutil.which("pactl"):
            self.detail = "pactl not found — install pulseaudio-utils"
            return False
        # already set up (daemon restart)? reuse instead of stacking modules
        sinks = self._pactl("list", "short", "sinks") or ""
        if SINK_NAME not in sinks:
            mid = self._pactl(
                "load-module", "module-null-sink",
                f"sink_name={SINK_NAME}",
                f"sink_properties=device.description={self.mic_name}Sink",
            )
            if not mid:
                self.detail = "failed to create null sink"
                return False
            self._module_ids.append(mid)
        sources = self._pactl("list", "short", "sources") or ""
        if "atomecho_mic" not in sources:
            mid = self._pactl(
                "load-module", "module-remap-source",
                f"master={SINK_NAME}.monitor",
                "source_name=atomecho_mic",
                f"source_properties=device.description={self.mic_name}",
            )
            if not mid:
                self.detail = "failed to create remap source"
                return False
            self._module_ids.append(mid)
        self.ok = True
        self.detail = f"virtual mic '{self.mic_name}' ready (source: atomecho_mic)"
        log.info(self.detail)
        return True

    def make_default_source(self) -> None:
        if not (self.ok and self.set_default and self.platform.startswith("linux")):
            return
        prev = self._pactl("get-default-source")
        # a crashed previous run can leave our own mic as default — never treat
        # that as the thing to restore to
        if prev and prev != "atomecho_mic":
            self._prev_default_source = prev
        self._pactl("set-default-source", "atomecho_mic")
        log.info("default source -> atomecho_mic (was %s)", prev)

    def restore_default_source(self) -> None:
        if not self.platform.startswith("linux"):
            return
        target = self._prev_default_source
        if not target:
            # no sane previous default known — pick the first real source
            listing = self._pactl("list", "short", "sources") or ""
            for line in listing.splitlines():
                parts = line.split("\t")
                if len(parts) > 1 and "atomecho" not in parts[1]:
                    target = parts[1]
                    break
        if target and self._pactl("get-default-source") == "atomecho_mic":
            self._pactl("set-default-source", target)
            log.info("default source restored -> %s", target)
        self._prev_default_source = None

    def route_own_stream(self) -> bool:
        """Find this process's playback stream and force it onto the null sink.
        Beats stream-restore rules that pin us to the previous default sink."""
        if not self.platform.startswith("linux"):
            return True
        import json as _json
        import os
        raw = self._pactl("--format=json", "list", "sink-inputs")
        if not raw:
            return False
        try:
            inputs = _json.loads(raw)
        except _json.JSONDecodeError:
            return False
        me = str(os.getpid())
        moved = False
        for si in inputs:
            props = si.get("properties", {})
            if props.get("application.process.id") == me:
                if self._pactl("move-sink-input", str(si["index"]), SINK_NAME) is not None:
                    log.info("moved sink-input %s -> %s", si["index"], SINK_NAME)
                    moved = True
        return moved

    # ---------- mac / windows ----------

    def _detect_named_device(self, needle: str, hint: str) -> bool:
        try:
            import sounddevice as sd
            for dev in sd.query_devices():
                if needle.lower() in dev["name"].lower() and dev["max_output_channels"] > 0:
                    self.ok = True
                    self.detail = f"found virtual device '{dev['name']}'"
                    return True
        except Exception as e:
            self.detail = f"audio query failed: {e}"
            return False
        self.detail = f"'{needle}' not found — {hint}"
        return False

    def playback_device(self) -> str | int | None:
        """Device sounddevice should play into so audio lands in the virtual mic."""
        try:
            import sounddevice as sd
        except Exception:
            return None
        if self.platform.startswith("linux"):
            # Route hints for both stacks: libpulse honors PULSE_SINK, the
            # PipeWire ALSA plugin honors PIPEWIRE_NODE. Neither is guaranteed
            # (stream-restore rules can override) — route_own_stream() is the
            # deterministic backstop.
            import os
            os.environ["PULSE_SINK"] = SINK_NAME
            os.environ["PIPEWIRE_NODE"] = SINK_NAME
            for i, dev in enumerate(sd.query_devices()):
                if dev["name"] in ("pulse", "default") and dev["max_output_channels"] > 0:
                    return i
            return None
        needle = "BlackHole" if self.platform == "darwin" else "CABLE Input"
        for i, dev in enumerate(sd.query_devices()):
            if needle.lower() in dev["name"].lower() and dev["max_output_channels"] > 0:
                return i
        return None
