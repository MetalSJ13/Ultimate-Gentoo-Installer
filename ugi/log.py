"""Logging: timestamped messages on the console and in a log file.

Command output is written raw (no prefix) to both the console and the file,
through the separate ``ugi.output`` logger.
"""

import logging
import sys
from pathlib import Path

LOG = logging.getLogger("ugi")
OUTPUT = logging.getLogger("ugi.output")

_file_handler: logging.FileHandler | None = None


def setup(log_file: Path | None, verbose: bool = False, quiet_output: bool = False) -> None:
    LOG.setLevel(logging.DEBUG)
    LOG.handlers.clear()
    OUTPUT.setLevel(logging.DEBUG)
    OUTPUT.handlers.clear()
    OUTPUT.propagate = False

    msg_fmt = logging.Formatter("[%(asctime)s] %(levelname)-5s %(message)s", "%Y-%m-%d %H:%M:%S")
    raw_fmt = logging.Formatter("%(message)s")

    console = logging.StreamHandler(sys.stderr)
    console.setLevel(logging.DEBUG if verbose else logging.INFO)
    console.setFormatter(msg_fmt)
    LOG.addHandler(console)

    out_console = logging.StreamHandler(sys.stderr)
    out_console.setLevel(logging.CRITICAL + 1 if quiet_output else logging.DEBUG)
    out_console.setFormatter(raw_fmt)
    OUTPUT.addHandler(out_console)

    global _file_handler
    _file_handler = None
    if log_file is not None:
        log_file.parent.mkdir(parents=True, exist_ok=True)
        _file_handler = logging.FileHandler(log_file, encoding="utf-8")
        _file_handler.setLevel(logging.DEBUG)
        _file_handler.setFormatter(msg_fmt)
        LOG.addHandler(_file_handler)
        out_file = logging.FileHandler(log_file, encoding="utf-8")
        out_file.setFormatter(raw_fmt)
        OUTPUT.addHandler(out_file)


def log_file_path() -> Path | None:
    return Path(_file_handler.baseFilename) if _file_handler else None
