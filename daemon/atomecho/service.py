"""Run-at-login service installers (Linux systemd user unit; docs cover macOS/Windows)."""

import subprocess
import sys
from pathlib import Path

UNIT_NAME = "atom-echo-claude.service"

UNIT_TEMPLATE = """[Unit]
Description=Atom Echo Claude Link daemon
After=network-online.target sound.target

[Service]
ExecStart={exec_path} run
Environment=ATOMECHO_SUPERVISED=1
Restart=on-failure
RestartSec=3
TimeoutStopSec=10

[Install]
WantedBy=default.target
"""


def _unit_path() -> Path:
    return Path.home() / ".config" / "systemd" / "user" / UNIT_NAME


def install_linux() -> str:
    exec_path = Path(sys.argv[0]).resolve()
    if exec_path.name != "atomecho":
        exec_path = Path(sys.executable).resolve().parent / "atomecho"
    p = _unit_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(UNIT_TEMPLATE.format(exec_path=exec_path))
    subprocess.run(["systemctl", "--user", "daemon-reload"], check=True)
    subprocess.run(["systemctl", "--user", "enable", "--now", UNIT_NAME], check=True)
    return f"installed + started: systemctl --user status {UNIT_NAME}"


def uninstall_linux() -> str:
    subprocess.run(["systemctl", "--user", "disable", "--now", UNIT_NAME], check=False)
    _unit_path().unlink(missing_ok=True)
    subprocess.run(["systemctl", "--user", "daemon-reload"], check=False)
    return "service removed"
