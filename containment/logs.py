"""Containment's own log, for troubleshooting."""
from __future__ import annotations

import logging
import logging.handlers
import os
import platform
import sys
from pathlib import Path

from . import __version__

log = logging.getLogger("containment")


def log_dir(data: Path) -> Path:
    d = data / "logs"
    d.mkdir(parents=True, exist_ok=True)
    return d


def setup(data: Path) -> Path:
    """Log to logs/containment.log, keeping the last few runs' worth."""
    f = log_dir(data) / "containment.log"
    if any(isinstance(h, logging.handlers.RotatingFileHandler) for h in log.handlers):
        return f
    if True:
        h = logging.handlers.RotatingFileHandler(f, maxBytes=1_000_000, backupCount=4, encoding="utf-8")
        h.setFormatter(logging.Formatter("%(asctime)s %(levelname)-7s %(message)s", "%Y-%m-%d %H:%M:%S"))
        log.addHandler(h)
        log.setLevel(logging.INFO)
        log.propagate = False
    log.info("Containment %s started on %s (Python %s)", __version__, platform.platform(), platform.python_version())
    if os.environ.get("APPIMAGE"):
        log.info("Running from %s", os.environ["APPIMAGE"])

    old = sys.excepthook

    def hook(t, v, tb):
        log.critical("Unhandled error", exc_info=(t, v, tb))
        old(t, v, tb)
    sys.excepthook = hook
    return f
