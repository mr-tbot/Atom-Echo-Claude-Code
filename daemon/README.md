# atom-echo-claude (daemon)

Python daemon bridging an M5Stack Atom Echo to Claude Code: wireless push-to-talk mic,
virtual microphone, chimes, LED state, and per-gesture key mappings.

Full documentation lives in the repository root: [../README.md](../README.md).
Protocol contract: [../docs/PROTOCOL.md](../docs/PROTOCOL.md).

```bash
python3 -m venv .venv && .venv/bin/pip install -e '.[keystroke]'
.venv/bin/atomecho run
```
