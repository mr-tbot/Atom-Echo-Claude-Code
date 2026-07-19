import logging
import logging.handlers
import os
from pathlib import Path


def state_dir() -> Path:
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData/Local"))
    else:
        base = Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state"))
    d = base / "atom-echo-claude"
    d.mkdir(parents=True, exist_ok=True)
    return d


def setup(verbose: bool = False) -> logging.Logger:
    log = logging.getLogger("atomecho")
    if log.handlers:
        return log
    log.setLevel(logging.DEBUG if verbose else logging.INFO)
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(name)s: %(message)s")

    con = logging.StreamHandler()
    con.setFormatter(fmt)
    log.addHandler(con)

    fh = logging.handlers.RotatingFileHandler(
        state_dir() / "daemon.log", maxBytes=2_000_000, backupCount=3
    )
    fh.setFormatter(fmt)
    log.addHandler(fh)
    return log
