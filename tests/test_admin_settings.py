"""The Settings tab: display, calendar view, weather and background options."""

from __future__ import annotations

import pytest

from dashboard.admin.settings import FIELDS, FIELDS_BY_PATH, SettingsError, clean_value
from dashboard.admin.store import AdminPaths, ConfigStore, StoreError
from dashboard.config import load_config


@pytest.fixture
def store(admin_project: AdminPaths) -> ConfigStore:
    return ConfigStore(admin_project)


def save(store: ConfigStore, settings: dict) -> dict:
    return store.apply({"revision": store.state()["revision"], "settings": settings})


def comment_lines(text: str) -> list[str]:
    return [line.strip() for line in text.splitlines() if line.strip().startswith("#")]


def test_state_lists_every_field_with_its_current_value(store: ConfigStore) -> None:
    state = store.state()
    assert set(state["settings"]) == {field.path for field in FIELDS}
    assert state["settings"]["weather.provider"] == "nws"
    assert state["settings"]["display.night_theme.start"] == "21:00"
    assert {item["path"] for item in state["settings_fields"]} == set(state["settings"])
    assert "server.port" not in state["settings"] and not any(p.startswith("admin.") for p in state["settings"])


def test_changing_settings_touches_only_those_lines_and_keeps_comments(
    store: ConfigStore, admin_project: AdminPaths
) -> None:
    original = admin_project.example.read_text(encoding="utf-8")
    state = save(
        store,
        {
            "display.night_theme.start": "20:30",
            "weather.provider": "openmeteo",
            "weather.fallback_provider": None,
            "weather.lat": 41.9,
            "backgrounds.folder": "pictures",
            "calendar_view.max_weeks": 5,
            "display.clock_show_seconds": False,
        },
    )
    written = admin_project.config.read_text(encoding="utf-8")
    assert comment_lines(written) == comment_lines(original)
    changed = {
        line for line in written.splitlines() if line not in original.splitlines()
    }
    assert len(changed) == 7
    assert state["settings"]["weather.provider"] == "openmeteo"
    assert state["settings"]["weather.fallback_provider"] is None
    config = load_config(admin_project.config, admin_project.palette, admin_project.env)
    assert config.display.night_theme.start == "20:30"
    assert config.weather.lat == 41.9 and config.weather.fallback_provider is None
    assert config.backgrounds.folder == "pictures"


def test_time_values_are_quoted_so_they_stay_text(store: ConfigStore, admin_project: AdminPaths) -> None:
    save(store, {"display.night_theme.end": "07:15"})
    assert 'end: "07:15"' in admin_project.config.read_text(encoding="utf-8")


def test_unchanged_settings_write_nothing(store: ConfigStore, admin_project: AdminPaths) -> None:
    save(store, {"weather.units": "imperial", "weather.lat": 41.8781})
    assert not admin_project.config.exists()


def test_keys_missing_from_the_file_are_added_when_changed(store: ConfigStore, admin_project: AdminPaths) -> None:
    admin_project.config.write_text(
        "# mine\nweather:\n  lat: 1.5\n  lon: 2.5\n  user_agent: x\ncalendars: []\n", encoding="utf-8"
    )
    save(store, {"weather.units": "metric", "backgrounds.change_minutes": 15, "weather.refresh_minutes": 30})
    text = admin_project.config.read_text(encoding="utf-8")
    assert text.startswith("# mine\n")
    config = load_config(admin_project.config, admin_project.palette, admin_project.env)
    assert config.weather.units == "metric" and config.backgrounds.change_minutes == 15


@pytest.mark.parametrize(
    "settings",
    [
        {"nope": 1},
        {"server.port": 9000},
        {"admin.enabled": True},
        {"weather.lat": True},
        {"weather.lat": 91},
        {"weather.lat": float("nan")},
        {"weather.provider": "other"},
        {"weather.user_agent": ""},
        {"weather.user_agent": "line\nbreak"},
        {"display.timezone": "Mars/Base"},
        {"display.timezone": "../x"},
        {"display.night_theme.start": "25:00"},
        {"display.night_theme.start": 2100},
        {"display.clock_show_seconds": "yes"},
        {"calendar_view.min_weeks": 0},
        {"calendar_view.max_events_per_day": 2.5},
        {"calendar_view.min_weeks": 6, "calendar_view.max_weeks": 2},
        {"backgrounds.folder": "../etc"},
        {"backgrounds.folder": "/etc"},
        {"backgrounds.folder": "a/../../b"},
        {"backgrounds.change_minutes": 0},
    ],
)
def test_bad_settings_are_rejected_and_nothing_is_written(
    store: ConfigStore, admin_project: AdminPaths, settings: dict
) -> None:
    with pytest.raises(StoreError):
        save(store, settings)
    assert not admin_project.config.exists()


def test_settings_and_calendars_can_be_saved_together(store: ConfigStore, admin_project: AdminPaths) -> None:
    state = store.state()
    calendars = [dict(c) for c in state["calendars"]]
    calendars[1]["name"] = "Holidays"
    store.apply({"revision": state["revision"], "calendars": calendars, "settings": {"weather.units": "metric"}})
    config = load_config(admin_project.config, admin_project.palette, admin_project.env)
    assert [c.name for c in config.calendars] == ["Home", "Holidays"]
    assert config.weather.units == "metric"


def test_every_field_accepts_its_own_current_value(store: ConfigStore) -> None:
    for path, value in store.state()["settings"].items():
        clean_value(FIELDS_BY_PATH[path], value)


def test_nullable_text_empties_to_none_but_required_text_does_not() -> None:
    assert clean_value(FIELDS_BY_PATH["weather.nws_station"], "  ") is None
    with pytest.raises(SettingsError):
        clean_value(FIELDS_BY_PATH["weather.user_agent"], "  ")
