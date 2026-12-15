"""Shared logging configuration."""

from __future__ import annotations

import logging
import logging.handlers
from pathlib import Path

LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"
PI_LOG_DIR = Path("/var/log/dashboard")  # tmpfs on the Pi (see deploy/var-log-dashboard.mount)
LOG_PATH = (PI_LOG_DIR if PI_LOG_DIR.is_dir() else Path("logs")) / "dashboard.log"


def setup_logging(level: int = logging.INFO, log_path: Path | None = LOG_PATH) -> None:
    """Configure console plus rotating-file logging without exposing source URLs."""
    handlers: list[logging.Handler] = [logging.StreamHandler()]
    if log_path is not None:
        try:
            log_path.parent.mkdir(parents=True, exist_ok=True)
            handlers.append(
                logging.handlers.RotatingFileHandler(
                    log_path, maxBytes=1_000_000, backupCount=3, encoding="utf-8"
                )
            )
        except OSError:
            pass  # Console logging still works if the log folder is not writable.
    logging.basicConfig(level=level, format=LOG_FORMAT, handlers=handlers)
