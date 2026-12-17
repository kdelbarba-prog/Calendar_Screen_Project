"""Shared pytest behavior for offline-by-default test runs."""

from __future__ import annotations

import pytest


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """Skip live tests unless pytest was explicitly invoked with ``-m live``."""
    if config.getoption("-m") == "live":
        return
    skip_live = pytest.mark.skip(reason="live tests require an explicit `pytest -m live` run")
    for item in items:
        if item.get_closest_marker("live") is not None:
            item.add_marker(skip_live)


@pytest.fixture
def admin_project(tmp_path):
    """A throwaway project folder with the shipped config example, palette and an empty .env."""
    import shutil
    from pathlib import Path

    from dashboard.admin.store import AdminPaths

    source = Path(__file__).resolve().parents[1] / "config"
    config_directory = tmp_path / "config"
    config_directory.mkdir()
    for name in ("config.example.yaml", "colors.yaml"):
        shutil.copyfile(source / name, config_directory / name)
    env_file = tmp_path / ".env"
    env_file.write_text("# private feed URLs\n", encoding="utf-8")
    env_file.chmod(0o600)
    return AdminPaths.for_project(tmp_path)
