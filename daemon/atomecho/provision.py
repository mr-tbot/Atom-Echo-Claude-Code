"""Serial provisioning of the Atom Echo (ATOMCFG protocol, see docs/PROTOCOL.md)."""

import json
import sys
import time

import serial
from serial.tools import list_ports


def find_port() -> str | None:
    """Best-effort guess at the Atom Echo serial port."""
    known, usbish = [], []
    for p in list_ports.comports():
        desc = (p.description or "").lower()
        if any(k in desc for k in ("m5stack", "cp210", "ch910", "ch340", "ft232",
                                   "usb serial", "uart")):
            known.append(p.device)
        elif "ttyUSB" in p.device or "ttyACM" in p.device or "COM" in p.device.upper():
            usbish.append(p.device)
    return (known or usbish or [None])[0]


def _send_and_wait(ser: serial.Serial, line: str, expect: str, timeout: float = 6.0) -> str | None:
    ser.reset_input_buffer()
    ser.write((line + "\n").encode())
    ser.flush()
    deadline = time.time() + timeout
    while time.time() < deadline:
        raw = ser.readline().decode(errors="replace").strip()
        if not raw:
            continue
        if raw.startswith(expect):
            return raw
        if raw.startswith("ATOMCFG ERR"):
            return raw
    return None


def provision(port: str, settings: dict, reboot: bool = True, verbose: bool = True) -> bool:
    """Write settings to the device NVS. Opening the port resets the ESP32 (DTR),
    so wait for boot before talking."""
    with serial.Serial(port, 115200, timeout=0.5) as ser:
        if verbose:
            print(f"waiting for device boot on {port}...")
        time.sleep(2.5)
        ser.reset_input_buffer()
        resp = _send_and_wait(ser, "ATOMCFG SET " + json.dumps(settings), "ATOMCFG OK")
        if resp is None or resp.startswith("ATOMCFG ERR"):
            print(f"provisioning failed: {resp or 'timeout'}", file=sys.stderr)
            return False
        if verbose:
            print("config saved to device NVS")
        if reboot:
            _send_and_wait(ser, "ATOMCFG REBOOT", "ATOMCFG OK", timeout=3.0)
            if verbose:
                print("device rebooting")
    return True


def read_config(port: str) -> dict | None:
    with serial.Serial(port, 115200, timeout=0.5) as ser:
        time.sleep(2.5)
        resp = _send_and_wait(ser, "ATOMCFG GET", "ATOMCFG CFG ")
        if resp is None:
            return None
        try:
            return json.loads(resp[len("ATOMCFG CFG "):])
        except json.JSONDecodeError:
            return None
