"""Configuration watcher used to restart the dashboard after admin-page edits."""

from __future__ import annotations

import threading
import time
from pathlib import Path

from dashboard.config import ConfigError
from dashboard.services.config_watch import (
    file_signature,
    restart_supported,
    watch_config,
    watched_paths,
)

FAST = 0.03


def run_watcher(paths, validate, on_valid_change):
    stop = threading.Event()
    thread = threading.Thread(
        target=watch_config, args=(stop, paths),
        kwargs={"validate": validate, "on_valid_change": on_valid_change, "interval": FAST}, daemon=True,
    )
    thread.start()
    return stop, thread


def wait_for(condition, timeout: float = 3.0) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if condition():
            return True
        time.sleep(0.02)
    return False


def test_watched_paths_cover_config_palettes_and_env(tmp_path: Path) -> None:
    names = [path.name for path in watched_paths(tmp_path)]
    assert names == ["config.yaml", "colors.yaml", "colors.local.yaml", ".env"]


def test_signature_marks_missing_files(tmp_path: Path) -> None:
    present = tmp_path / "a"
    present.write_text("x")
    signature = file_signature([present, tmp_path / "missing"])
    assert signature[str(present)] is not None and signature[str(tmp_path / "missing")] is None


def test_restart_detection() -> None:
    assert restart_supported({"INVOCATION_ID": "abc"}) is True
    assert restart_supported({}) is False
    assert restart_supported({"INVOCATION_ID": "abc", "DASHBOARD_RESTART_ON_CONFIG_CHANGE": "0"}) is False
    assert restart_supported({"DASHBOARD_RESTART_ON_CONFIG_CHANGE": "yes"}) is True


def test_valid_change_triggers_callback_once_after_files_settle(tmp_path: Path) -> None:
    config, env = tmp_path / "config.yaml", tmp_path / ".env"
    config.write_text("a: 1\n")
    validated, changed = [], []
    stop, thread = run_watcher([config, env], lambda: validated.append(1), lambda: changed.append(1))
    try:
        env.write_text("X=1\n")  # a multi-file save: .env first, config.yaml right after
        time.sleep(FAST / 2)
        config.write_text("a: 2\n")
        assert wait_for(lambda: changed)
        time.sleep(FAST * 4)
        assert len(changed) == 1 and len(validated) == 1
    finally:
        stop.set()
        thread.join(timeout=2)


def test_invalid_change_is_ignored_and_later_fix_is_picked_up(tmp_path: Path, caplog) -> None:
    config = tmp_path / "config.yaml"
    config.write_text("ok: true\n")
    state = {"valid": False}
    changed = []

    def validate() -> None:
        if not state["valid"]:
            raise ConfigError("calendars[0].color references unknown palette name 'nope'.")

    stop, thread = run_watcher([config], validate, lambda: changed.append(1))
    try:
        config.write_text("ok: false\n")
        assert wait_for(lambda: "not valid" in caplog.text)
        assert changed == []
        state["valid"] = True
        config.write_text("ok: maybe, fixed\n")
        assert wait_for(lambda: changed)
    finally:
        stop.set()
        thread.join(timeout=2)
    assert "unknown palette name" in caplog.text


def test_watching_continues_after_a_change_when_no_restart_happens(tmp_path: Path) -> None:
    config = tmp_path / "config.yaml"
    config.write_text("v: 0\n")
    changed = []
    stop, thread = run_watcher([config], lambda: None, lambda: changed.append(1))
    try:
        config.write_text("v: 1\n")
        assert wait_for(lambda: len(changed) == 1)
        config.write_text("v: 22\n")
        assert wait_for(lambda: len(changed) == 2)
    finally:
        stop.set()
        thread.join(timeout=2)


def test_stopping_ends_the_watcher(tmp_path: Path) -> None:
    stop, thread = run_watcher([tmp_path / "x"], lambda: None, lambda: None)
    stop.set()
    thread.join(timeout=2)
    assert not thread.is_alive()
