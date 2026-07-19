"""Optional OS-level keystroke injection — the fallback trigger path when no
VSCode extension client is connected (or for non-VSCode use).

Uses pynput (X11 / Windows / macOS). On Wayland this does not work — use the
VSCode extension path, which needs no OS injection at all.
"""

import logging

log = logging.getLogger("atomecho.keys")

_KEYMAP = {
    "ctrl": "ctrl", "alt": "alt", "shift": "shift", "cmd": "cmd", "super": "cmd",
    "esc": "esc", "escape": "esc", "enter": "enter", "tab": "tab", "space": "space",
}


def send_keystroke(combo: str) -> bool:
    """combo like 'ctrl+d' or 'esc'. Returns True on success."""
    try:
        from pynput.keyboard import Controller, Key
    except ImportError:
        log.warning("pynput not installed — `pip install atom-echo-claude[keystroke]`")
        return False
    try:
        kb = Controller()
        parts = [p.strip().lower() for p in combo.split("+") if p.strip()]
        mods = [p for p in parts[:-1]]
        key = parts[-1] if parts else ""
        if not key:
            return False
        key_obj = getattr(Key, _KEYMAP.get(key, "___"), None) or key
        mod_objs = [getattr(Key, _KEYMAP.get(m, m)) for m in mods]
        for m in mod_objs:
            kb.press(m)
        kb.press(key_obj)
        kb.release(key_obj)
        for m in reversed(mod_objs):
            kb.release(m)
        log.info("injected keystroke: %s", combo)
        return True
    except Exception as e:
        log.error("keystroke injection failed (%s): %s — Wayland? use the VSCode extension", combo, e)
        return False
