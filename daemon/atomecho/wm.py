"""OS window management helpers (Linux X11/XWayland via wmctrl + xdotool).

VSCode on Linux runs as an XWayland client even under Wayland sessions, so
wmctrl/xdotool can raise its windows and send it keys. On macOS/Windows the
raise is a no-op (the trigger retarget still works) and Enter falls back to
pynput if installed.
"""

import logging
import shutil
import subprocess
import sys

log = logging.getLogger("atomecho.wm")


def _run(cmd: list[str], timeout: float = 3.0) -> bool:
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        if r.returncode != 0:
            log.debug("%s failed: %s", cmd[0], r.stderr.strip())
            return False
        return True
    except (OSError, subprocess.TimeoutExpired) as e:
        log.debug("%s error: %s", cmd[0], e)
        return False


def raise_vscode_window(name: str) -> bool:
    """Bring the VSCode window whose title contains `name` to the front."""
    if not sys.platform.startswith("linux"):
        return False
    if not name:
        return False
    if shutil.which("wmctrl"):
        # -a matches a title substring; VSCode titles end "<file> - <folder> - Visual Studio Code"
        if _run(["wmctrl", "-a", f"{name} - Visual Studio Code"]) or _run(["wmctrl", "-a", name]):
            log.info("raised VSCode window: %s", name)
            return True
    if shutil.which("xdotool"):
        if _run(["xdotool", "search", "--name", f"{name}.*Visual Studio Code",
                 "windowactivate"]):
            log.info("raised VSCode window (xdotool): %s", name)
            return True
    log.warning("could not raise window '%s' (wmctrl/xdotool missing or Wayland-native app)", name)
    return False


def _press_keys(xdo_keys: list[str], pynput_fallback) -> bool:
    """Send key chords to the focused window (xdotool first, pynput fallback)."""
    if sys.platform.startswith("linux") and shutil.which("xdotool"):
        if _run(["xdotool", "key", "--clearmodifiers", *xdo_keys]):
            log.info("sent keys via xdotool: %s", xdo_keys)
            return True
    try:
        pynput_fallback()
        log.info("sent keys via pynput fallback")
        return True
    except Exception as e:
        log.warning("could not send keys %s: %s", xdo_keys, e)
        return False


def press_enter() -> bool:
    """Press Enter in the currently focused window (submits the Claude prompt)."""
    def fb():
        from pynput.keyboard import Controller, Key
        kb = Controller()
        kb.press(Key.enter)
        kb.release(Key.enter)
    return _press_keys(["Return"], fb)


_PYNPUT_SPECIAL = {
    "return": "enter", "enter": "enter", "backspace": "backspace", "escape": "esc",
    "esc": "esc", "tab": "tab", "space": "space", "delete": "delete",
    "up": "up", "down": "down", "left": "left", "right": "right",
    "home": "home", "end": "end", "page_up": "page_up", "page_down": "page_down",
}
_PYNPUT_MODS = {"ctrl", "alt", "shift", "super", "cmd"}


def send_combo(combo: str) -> bool:
    """Fire a user-defined key sequence, e.g. "ctrl+d" or "ctrl+a BackSpace".
    Space-separated chords are pressed in order; xdotool syntax on Linux."""
    chords = [c for c in combo.split() if c]
    if not chords:
        return False

    def fb():
        from pynput.keyboard import Controller, Key
        kb = Controller()
        for chord in chords:
            parts = [p.strip() for p in chord.split("+") if p.strip()]
            mods = [p.lower() for p in parts[:-1]]
            key = parts[-1]
            key_obj = getattr(Key, _PYNPUT_SPECIAL.get(key.lower(), "___"), None) \
                or (key if len(key) == 1 else None)
            if key_obj is None:
                raise ValueError(f"unknown key '{key}' in combo '{combo}'")
            mod_objs = [getattr(Key, m if m != "super" else "cmd") for m in mods
                        if m in _PYNPUT_MODS]
            for m in mod_objs:
                kb.press(m)
            kb.press(key_obj)
            kb.release(key_obj)
            for m in reversed(mod_objs):
                kb.release(m)
    return _press_keys(chords, fb)


def clear_input() -> bool:
    """Select-all + backspace in the focused window (wipes the Claude prompt)."""
    def fb():
        from pynput.keyboard import Controller, Key
        kb = Controller()
        with kb.pressed(Key.ctrl):
            kb.press("a")
            kb.release("a")
        kb.press(Key.backspace)
        kb.release(Key.backspace)
    return _press_keys(["ctrl+a", "BackSpace"], fb)
