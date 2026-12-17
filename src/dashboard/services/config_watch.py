"""Watch the configuration files and restart the dashboard when they change.

The admin page edits ``config.yaml``, ``colors.yaml``/``colors.local.yaml`` and ``.env``.
This watcher notices those edits, waits for the writes to settle, checks that the new
configuration actually loads, and only then asks the process to exit so that its
supervisor (systemd, ``Restart=always``) starts it again with the new settings. An
invalid configuration is reported in the log and the running one is kept.
"""

from __future__ import annotations

import logging
import os
import threading
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path

from dashboard.config import (
    CONFIG_DIRECTORY,
    LOCAL_PALETTE_FILENAME,
    PALETTE_FILENAME,
    PROJECT_ROOT,
    ConfigError,
)

logger = logging.getLogger(__name__)
CONFIG_WATCH_INTERVAL_SECONDS = 2.0
RESTART_OVERRIDE_VARIABLE = "DASHBOARD_RESTART_ON_CONFIG_CHANGE"

Signature = dict[str, tuple[int, int] | None]


def watched_paths(project_root: Path = PROJECT_ROOT) -> list[Path]:
    """Return the files whose changes should reload the dashboard."""
    config_directory = project_root / CONFIG_DIRECTORY.name
    return [
        config_directory / "config.yaml",
        config_directory / PALETTE_FILENAME,
        config_directory / LOCAL_PALETTE_FILENAME,
        project_root / ".env",
    ]


def file_signature(paths: Iterable[Path]) -> Signature:
    """Map each path to ``(mtime_ns, size)``, or ``None`` when the file does not exist."""
    signature: Signature = {}
    for path in paths:
        try:
            info = path.stat()
            signature[str(path)] = (info.st_mtime_ns, info.st_size)
        except OSError:
            signature[str(path)] = None
    return signature


def restart_supported(environ: Mapping[str, str] | None = None) -> bool:
    """Return True when exiting will lead to a restart (running under systemd).

    ``DASHBOARD_RESTART_ON_CONFIG_CHANGE=1`` or ``=0`` overrides the detection.
    """
    environment = os.environ if environ is None else environ
    override = environment.get(RESTART_OVERRIDE_VARIABLE)
    if override is not None:
        return override.strip().lower() in {"1", "true", "yes", "on"}
    return bool(environment.get("INVOCATION_ID"))


def watch_config(
    stop_event: threading.Event,
    paths: Iterable[Path],
    *,
    validate: Callable[[], object],
    on_valid_change: Callable[[], None],
    interval: float = CONFIG_WATCH_INTERVAL_SECONDS,
) -> None:
    """Poll the files; after each change settles, validate and call ``on_valid_change``."""
    watched = list(paths)
    previous = file_signature(watched)
    while not stop_event.wait(interval):
        current = file_signature(watched)
        if current == previous:
            continue
        while not stop_event.wait(interval):  # let multi-file saves finish
            settled = file_signature(watched)
            if settled == current:
                break
            current = settled
        if stop_event.is_set():
            return
        previous = current
        try:
            validate()
        except Exception as exc:
            detail = str(exc) if isinstance(exc, ConfigError) else type(exc).__name__
            logger.error("Configuration changed but is not valid; keeping the running one. %s", detail)
            continue
        on_valid_change()
        # When the callback asked for a restart it set ``stop_event``, which ends this loop.
