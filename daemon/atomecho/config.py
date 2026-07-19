"""Daemon configuration: TOML file at ~/.config/atom-echo-claude/config.toml.

Every option here is also surfaced in the VSCode extension settings UI
(GET/PUT /config keeps them in sync).
"""

import os
from dataclasses import dataclass, field, asdict
from pathlib import Path

import tomlkit

from . import DEVICE_PORT, API_PORT


def config_dir() -> Path:
    if os.name == "nt":
        base = Path(os.environ.get("APPDATA", Path.home() / "AppData/Roaming"))
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config"))
    d = base / "atom-echo-claude"
    d.mkdir(parents=True, exist_ok=True)
    return d


def config_path() -> Path:
    return config_dir() / "config.toml"


@dataclass
class NetworkCfg:
    device_port: int = DEVICE_PORT
    api_port: int = API_PORT
    api_bind: str = "127.0.0.1"  # set 0.0.0.0 to allow remote VSCode instances (LAN/VPN);
                                 # REQUIRES api_token when not loopback
    api_token: str = ""          # bearer token for the local API; auto-generated when
                                 # api_bind is opened up. Clients send X-AtomEcho-Token.
    mdns: bool = True
    advertise_ip: str = ""  # empty = auto (best physical-adapter IPv4, VPN/virtual excluded)
    device_token: str = ""  # shared secret with the device; auto-generated on first run


@dataclass
class AudioCfg:
    output_device: str = ""        # empty = auto-detect (virtual sink / BlackHole / VB-Cable)
    auto_virtual_mic: bool = True  # Linux: auto-create null-sink + remap-source via pactl
    set_default_source: bool = True  # make the Atom Echo mic the default input while streaming
    mic_name: str = "AtomEchoMic"
    buffer_ms: int = 400           # ring buffer cap before oldest audio is dropped


@dataclass
class ChimesCfg:
    enabled: bool = True
    volume: float = 0.7            # sent to device with tone messages
    complete: str = "complete"     # event -> chime name mapping ("" disables)
    attention: str = "attention"
    error: str = "error"
    working: str = ""              # silent by default — LED only
    connect_chime: bool = True
    voice_feedback: bool = True    # voice_on / voice_off chimes


@dataclass
class TriggerCfg:
    send_enter: bool = True       # long press: daemon presses Enter to submit the prompt
    send_delay_ms: int = 800      # wait for dictation to finalize before Enter
    raise_window: bool = True     # double press: raise the next VSCode window (wmctrl)
    clear_input: bool = True      # triple press: ctrl+a backspace wipes the Claude input


@dataclass
class ActionsCfg:
    """Standalone / custom keystroke mode — makes the button drive ANY software.

    mode:
      auto      VSCode extension handles gestures when connected; the key combos
                below fire only when NO VSCode client is connected
      keystroke ALWAYS fire the key combos (VSCode clients get status only)
      vscode    never fire combos (extension-only)

    Combo syntax: xdotool style, space-separated chords pressed in order,
    e.g. "ctrl+d", "ctrl+a BackSpace", "ctrl+shift+p". Empty = no action.
    """
    mode: str = "auto"
    press: str = "ctrl+d"
    doublepress: str = ""
    triplepress: str = "ctrl+a BackSpace"
    longpress: str = "Return"
    press_toggles_mic: bool = True  # press still starts/pauses the wireless mic stream


@dataclass
class Config:
    network: NetworkCfg = field(default_factory=NetworkCfg)
    audio: AudioCfg = field(default_factory=AudioCfg)
    chimes: ChimesCfg = field(default_factory=ChimesCfg)
    trigger: TriggerCfg = field(default_factory=TriggerCfg)
    actions: ActionsCfg = field(default_factory=ActionsCfg)

    def to_dict(self) -> dict:
        return asdict(self)

    @staticmethod
    def _coerce(cur, v):
        """Type-safe coercion: bool('false') must be False, ints must be numeric."""
        if isinstance(cur, bool):
            if isinstance(v, bool):
                return v
            if isinstance(v, str) and v.lower() in ("true", "false", "1", "0"):
                return v.lower() in ("true", "1")
            raise ValueError(f"not a bool: {v!r}")
        if isinstance(cur, int) and not isinstance(cur, bool):
            return int(v)
        if isinstance(cur, float):
            return float(v)
        if isinstance(cur, str):
            if isinstance(v, (str, int, float)) and not isinstance(v, bool):
                return str(v)
            raise ValueError(f"not a string: {v!r}")
        return v

    def merge(self, patch: dict) -> None:
        for section, values in patch.items():
            target = getattr(self, section, None)
            if target is None or not isinstance(values, dict):
                continue
            for k, v in values.items():
                if hasattr(target, k):
                    cur = getattr(target, k)
                    try:
                        setattr(target, k, self._coerce(cur, v))
                    except (TypeError, ValueError):
                        pass

    @classmethod
    def load(cls) -> "Config":
        cfg = cls()
        p = config_path()
        if p.exists():
            try:
                data = tomlkit.parse(p.read_text())
                cfg.merge({k: dict(v) for k, v in data.items() if isinstance(v, dict)})
            except Exception:
                pass  # corrupt config: fall back to defaults, don't crash the daemon
        import secrets
        if not cfg.network.device_token:
            cfg.network.device_token = secrets.token_hex(16)
        # opening the API beyond loopback without a token would hand the mic to the LAN
        if cfg.network.api_bind not in ("127.0.0.1", "localhost") and not cfg.network.api_token:
            cfg.network.api_token = secrets.token_hex(16)
        return cfg

    def save(self) -> None:
        doc = tomlkit.document()
        for section, values in self.to_dict().items():
            t = tomlkit.table()
            for k, v in values.items():
                t[k] = v
            doc[section] = t
        config_path().write_text(tomlkit.dumps(doc))
