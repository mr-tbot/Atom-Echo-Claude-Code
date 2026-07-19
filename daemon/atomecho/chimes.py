"""Canonical named chimes. Must stay identical to the firmware table (docs/PROTOCOL.md)."""

# name -> list of (freq_hz, duration_ms); freq 0 = rest
CHIMES: dict[str, list[tuple[int, int]]] = {
    "connect":   [(523, 80), (0, 30), (784, 120)],
    "complete":  [(784, 90), (0, 20), (1047, 90), (0, 20), (1319, 140)],
    "attention": [(988, 150), (0, 80), (988, 150), (0, 80), (988, 150)],
    "error":     [(330, 200), (0, 40), (262, 300)],
    "voice_on":  [(660, 60), (0, 20), (880, 90)],
    "voice_off": [(880, 60), (0, 20), (660, 90)],
    "wipe":      [(880, 60), (660, 60), (440, 90)],
}

# Claude Code hook event -> default chime name ("" = silent)
EVENT_CHIMES = {
    "complete": "complete",
    "attention": "attention",
    "error": "error",
    "working": "",
}

# Claude Code hook event -> device LED semantic state
EVENT_LED = {
    "complete": "ready",
    "attention": "attention",
    "error": "error",
    "working": "working",
}
