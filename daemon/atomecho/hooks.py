"""Install/uninstall Claude Code hooks that ping this daemon on task completion
and when Claude needs attention. Merges into ~/.claude/settings.json (backed up)."""

import json
import shutil
import time
from pathlib import Path

from . import API_PORT

MARKER = "atom-echo-claude"


def _hook_command(event: str, api_port: int) -> str:
    # -m 2: never block Claude if the daemon is down; X-AtomEcho: CSRF guard
    return (f"curl -s -m 2 -X POST -H 'X-AtomEcho: 1' "
            f"http://127.0.0.1:{api_port}/event/{event} "
            f">/dev/null 2>&1 || true  # {MARKER}")


def settings_path() -> Path:
    return Path.home() / ".claude" / "settings.json"


HOOK_EVENTS = {
    "Stop": "complete",           # Claude finished -> complete chime + green LED
    "Notification": "attention",  # Claude needs input -> attention chime + yellow LED
    "UserPromptSubmit": "working",  # Claude starts working -> blue breathing LED
}


def install(api_port: int = API_PORT) -> list[str]:
    p = settings_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    settings = {}
    if p.exists():
        shutil.copy2(p, p.with_suffix(f".json.bak-{int(time.time())}"))
        try:
            settings = json.loads(p.read_text())
        except json.JSONDecodeError:
            raise SystemExit(f"{p} is not valid JSON — fix it first, not overwriting")
    hooks = settings.setdefault("hooks", {})
    added = []
    for hook_name, event in HOOK_EVENTS.items():
        entries = hooks.setdefault(hook_name, [])
        cmd = _hook_command(event, api_port)
        already = any(
            MARKER in h.get("command", "")
            for e in entries for h in e.get("hooks", [])
        )
        if not already:
            entries.append({"hooks": [{"type": "command", "command": cmd}]})
            added.append(hook_name)
    p.write_text(json.dumps(settings, indent=2) + "\n")
    return added


def uninstall() -> list[str]:
    p = settings_path()
    if not p.exists():
        return []
    try:
        settings = json.loads(p.read_text())
    except json.JSONDecodeError:
        raise SystemExit(f"{p} is not valid JSON — fix it first, not touching it")
    shutil.copy2(p, p.with_suffix(f".json.bak-{int(time.time())}"))
    hooks = settings.get("hooks", {})
    removed = []
    for hook_name in list(hooks.keys()):
        after = []
        touched = False
        for entry in hooks[hook_name]:
            entry_hooks = entry.get("hooks", [])
            ours = [h for h in entry_hooks if MARKER in h.get("command", "")]
            if not ours:
                after.append(entry)  # not our entry — keep verbatim, even if odd-shaped
                continue
            touched = True
            remaining = [h for h in entry_hooks if MARKER not in h.get("command", "")]
            if remaining:
                entry["hooks"] = remaining
                after.append(entry)
        if touched:
            removed.append(hook_name)
        if after:
            hooks[hook_name] = after
        elif hook_name in hooks and touched:
            del hooks[hook_name]
    p.write_text(json.dumps(settings, indent=2) + "\n")
    return removed
