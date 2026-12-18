"""Validation, comment preservation and safety rules of the admin ConfigStore."""

from __future__ import annotations

import os
import stat
from pathlib import Path

import pytest
import yaml

from dashboard.admin.store import (
    AdminPaths,
    ConfigStore,
    RevisionConflict,
    StoreError,
    validate_feed_url,
)
from dashboard.config import ConfigError, load_config, load_palette

PROJECT_ROOT = Path(__file__).resolve().parents[1]
FEED = "https://calendar.example/private/abc123/basic.ics"
MINT = {"bg": "#2A9D8F", "fg": "#FFFFFF", "tentative_bg": "#CFEAE6", "tentative_fg": "#10302C"}


@pytest.fixture
def store(admin_project: AdminPaths) -> ConfigStore:
    return ConfigStore(admin_project)


def comment_lines(text: str) -> list[str]:
    return [line.strip() for line in text.splitlines() if line.strip().startswith("#")]


def calendars_payload(state: dict, *extra: dict) -> list[dict]:
    return [dict(calendar) for calendar in state["calendars"]] + list(extra)


def new_ics(name: str = "Soccer", **overrides) -> dict:
    return {"index": None, "name": name, "type": "ics", "color": "green", "enabled": True, "url": FEED, **overrides}


# ------------------------------------------------------------------ reading


def test_state_reads_example_when_config_yaml_is_missing(store: ConfigStore) -> None:
    state = store.state()
    assert state["config_file"] == "config.example.yaml"
    assert [c["name"] for c in state["calendars"]] == ["Home", "US Holidays"]
    assert state["error"] is None
    assert "blue" in state["palette"] and state["shipped_palette"] == state["palette"]


def test_state_never_contains_feed_urls(store: ConfigStore) -> None:
    store.apply({"revision": store.state()["revision"], "calendars": calendars_payload(store.state(), new_ics())})
    assert FEED not in repr(store.state())
    assert store.state()["calendars"][-1]["url_set"] is True


def test_invalid_config_is_reported_not_raised(store: ConfigStore, admin_project: AdminPaths) -> None:
    admin_project.config.write_text("weather:\n  lat: 999\n  lon: 0\n  user_agent: x\n", encoding="utf-8")
    state = store.state()
    assert "problem" in state["error"] and state["calendars"] == []


# ------------------------------------------------------------------ palette


def test_palette_edit_and_add_go_to_local_file_only(store: ConfigStore, admin_project: AdminPaths) -> None:
    state = store.state()
    palette = dict(state["palette"])
    palette["mint"] = MINT
    palette["blue"] = {**palette["blue"], "bg": "#112233"}
    shipped_before = admin_project.palette.read_text(encoding="utf-8")
    new_state = store.apply({"revision": state["revision"], "palette": palette})

    assert admin_project.palette.read_text(encoding="utf-8") == shipped_before
    assert not admin_project.config.exists()
    local = admin_project.local_palette.read_text(encoding="utf-8")
    assert local.startswith("# Custom and edited calendar colors")
    assert new_state["palette"]["mint"] == MINT and new_state["palette"]["blue"]["bg"] == "#112233"
    assert new_state["shipped_palette"]["blue"]["bg"] == "#1F4E8C"


def test_local_palette_is_merged_by_load_palette(
    store: ConfigStore, admin_project: AdminPaths, monkeypatch: pytest.MonkeyPatch
) -> None:
    state = store.state()
    store.apply({"revision": state["revision"], "palette": {**state["palette"], "mint": MINT}})
    monkeypatch.setattr("dashboard.config.CONFIG_DIRECTORY", admin_project.config.parent)
    merged = load_palette()
    assert merged["mint"].bg == "#2A9D8F" and merged["blue"].bg == "#1F4E8C"


def test_resetting_an_edited_color_removes_its_override(store: ConfigStore, admin_project: AdminPaths) -> None:
    state = store.state()
    edited = {**state["palette"], "blue": {**state["palette"]["blue"], "bg": "#112233"}}
    state = store.apply({"revision": state["revision"], "palette": edited})
    store.apply({"revision": state["revision"], "palette": {**state["palette"], "blue": state["shipped_palette"]["blue"]}})
    assert "blue" not in (yaml.safe_load(admin_project.local_palette.read_text(encoding="utf-8")) or {})


def test_deleting_a_custom_color_keeps_the_hand_written_comments(store: ConfigStore, admin_project: AdminPaths) -> None:
    state = store.state()
    state = store.apply({"revision": state["revision"], "palette": {**state["palette"], "mint": MINT}})
    text = admin_project.local_palette.read_text(encoding="utf-8")
    admin_project.local_palette.write_text(text.replace("mint:", "# my favourite\nmint:"), encoding="utf-8")
    state = store.state()
    without = {k: v for k, v in state["palette"].items() if k != "mint"}
    store.apply({"revision": state["revision"], "palette": without})
    result = admin_project.local_palette.read_text(encoding="utf-8")
    assert "mint" not in result and "# Custom and edited calendar colors" in result


@pytest.mark.parametrize(
    "mutate, message",
    [
        (lambda p: p.pop("blue"), "cannot be deleted"),
        (lambda p: p.update({"Bad Name": MINT}), "Color names"),
        (lambda p: p.update({"mint": {**MINT, "bg": "red"}}), "six-digit"),
        (lambda p: p.update({"mint": {"bg": "#000000"}}), "exactly these fields"),
    ],
)
def test_bad_palettes_are_rejected(store: ConfigStore, mutate, message: str) -> None:
    state = store.state()
    palette = {k: dict(v) for k, v in state["palette"].items()}
    mutate(palette)
    with pytest.raises(StoreError, match=message):
        store.apply({"revision": state["revision"], "palette": palette})


def test_cannot_delete_a_color_that_a_calendar_uses(store: ConfigStore) -> None:
    state = store.state()
    state = store.apply({"revision": state["revision"], "palette": {**state["palette"], "mint": MINT}})
    calendars = calendars_payload(state)
    calendars[1]["color"] = "mint"
    state = store.apply({"revision": state["revision"], "calendars": calendars})
    without = {k: v for k, v in state["palette"].items() if k != "mint"}
    with pytest.raises(StoreError, match="color that does not exist"):
        store.apply({"revision": state["revision"], "palette": without})


# ------------------------------------------------------------------ calendars


def test_adding_a_calendar_creates_config_yaml_from_example_keeping_comments(
    store: ConfigStore, admin_project: AdminPaths
) -> None:
    example = admin_project.example.read_text(encoding="utf-8")
    state = store.state()
    state = store.apply({"revision": state["revision"], "calendars": calendars_payload(state, new_ics("Kids Soccer", emoji="⚽"))})

    text = admin_project.config.read_text(encoding="utf-8")
    assert comment_lines(text) == comment_lines(example)
    created = state["calendars"][-1]
    assert created["url_env_var"] == "KIDS_SOCCER_CALENDAR_URL" and created["emoji"] == "⚽"
    env = admin_project.env.read_text(encoding="utf-8")
    assert env.startswith("# private feed URLs\n") and f"KIDS_SOCCER_CALENDAR_URL={FEED}" in env
    assert stat.S_IMODE(admin_project.env.stat().st_mode) == (0o600 if os.name != "nt" else stat.S_IMODE(admin_project.env.stat().st_mode))


def test_saved_files_load_with_the_real_loader(
    store: ConfigStore, admin_project: AdminPaths, monkeypatch: pytest.MonkeyPatch
) -> None:
    state = store.state()
    store.apply({"revision": state["revision"], "calendars": calendars_payload(state, new_ics())})
    # load_config() copies .env values into os.environ; make sure that is undone after this test.
    monkeypatch.setenv("SOCCER_CALENDAR_URL", "placeholder")
    monkeypatch.delenv("SOCCER_CALENDAR_URL")
    config = load_config(
        config_path=admin_project.config,
        colors_path=admin_project.palette,
        env_path=admin_project.env,
    )
    soccer = config.calendars[-1]
    assert soccer.url.get_secret_value() == FEED and soccer.enabled


def test_editing_an_existing_calendar_changes_only_those_lines(store: ConfigStore, admin_project: AdminPaths) -> None:
    state = store.state()
    calendars = calendars_payload(state)
    calendars[1].update(color="orange", refresh_minutes=15, exclude=["Valentine's Day"])
    store.apply({"revision": state["revision"], "calendars": calendars})
    text = admin_project.config.read_text(encoding="utf-8")
    example = admin_project.example.read_text(encoding="utf-8")
    changed = [line for line in text.splitlines() if line not in example.splitlines()]
    assert sorted(changed) == sorted(
        ['    color: orange', '    exclude: ["Valentine\'s Day"]', "    refresh_minutes: 15"]
    )


def test_unchanged_values_are_not_written_back(store: ConfigStore, admin_project: AdminPaths) -> None:
    state = store.state()
    store.apply({"revision": state["revision"], "calendars": calendars_payload(state)})
    assert not admin_project.config.exists()


def test_deleting_a_calendar_removes_its_comments_and_feed_variable(store: ConfigStore, admin_project: AdminPaths) -> None:
    state = store.state()
    state = store.apply({"revision": state["revision"], "calendars": calendars_payload(state, new_ics())})
    kept = [c for c in calendars_payload(state) if c["name"] != "Soccer"]
    state = store.apply({"revision": state["revision"], "calendars": kept})
    assert "SOCCER_CALENDAR_URL" not in admin_project.env.read_text(encoding="utf-8")
    assert [c["name"] for c in state["calendars"]] == ["Home", "US Holidays"]
    assert comment_lines(admin_project.config.read_text(encoding="utf-8")) == comment_lines(
        admin_project.example.read_text(encoding="utf-8")
    )


def test_a_feed_variable_shared_by_a_kept_calendar_is_not_removed(store: ConfigStore, admin_project: AdminPaths) -> None:
    state = store.state()
    state = store.apply({"revision": state["revision"], "calendars": calendars_payload(state, new_ics("A"))})
    assert state["calendars"][-1]["url_env_var"] == "A_CALENDAR_URL"
    state = store.apply({"revision": state["revision"], "calendars": calendars_payload(state, new_ics("A!"))})
    assert state["calendars"][-1]["url_env_var"] == "A_2_CALENDAR_URL"


def test_replacing_a_feed_url_keeps_the_variable_name(store: ConfigStore, admin_project: AdminPaths) -> None:
    state = store.state()
    state = store.apply({"revision": state["revision"], "calendars": calendars_payload(state, new_ics())})
    calendars = calendars_payload(state)
    calendars[-1]["url"] = "https://other.example/new.ics"
    store.apply({"revision": state["revision"], "calendars": calendars})
    env = admin_project.env.read_text(encoding="utf-8")
    assert "SOCCER_CALENDAR_URL=https://other.example/new.ics" in env and FEED not in env


@pytest.mark.parametrize(
    "payload, message",
    [
        (new_ics(url=""), "no feed URL"),
        (new_ics(url="ftp://x.example/a.ics"), "https://"),
        (new_ics(name="home"), "unique"),
        (new_ics(name=""), "needs a name"),
        (new_ics(color="nope"), "does not exist"),
        (new_ics(refresh_minutes=0), "refresh_minutes"),
        (new_ics(refresh_minutes="5"), "invalid value"),
        (new_ics(enabled="yes"), "invalid value"),
        (new_ics(type="caldav"), "unknown calendar type"),
    ],
)
def test_bad_calendars_are_rejected_and_nothing_is_written(
    store: ConfigStore, admin_project: AdminPaths, payload: dict, message: str
) -> None:
    state = store.state()
    with pytest.raises(StoreError, match=message):
        store.apply({"revision": state["revision"], "calendars": calendars_payload(state, payload)})
    assert not admin_project.config.exists()
    assert admin_project.env.read_text(encoding="utf-8") == "# private feed URLs\n"


def test_calendar_type_cannot_change(store: ConfigStore) -> None:
    state = store.state()
    calendars = calendars_payload(state)
    calendars[1]["type"] = "ics"
    with pytest.raises(StoreError, match="cannot be changed"):
        store.apply({"revision": state["revision"], "calendars": calendars})


def test_a_disabled_calendar_needs_no_url(store: ConfigStore) -> None:
    state = store.state()
    state = store.apply({"revision": state["revision"], "calendars": calendars_payload(state, new_ics(enabled=False, url=""))})
    assert state["calendars"][-1]["enabled"] is False and state["calendars"][-1]["url_set"] is False


def test_removing_every_calendar_and_adding_one_again(store: ConfigStore) -> None:
    state = store.state()
    state = store.apply({"revision": state["revision"], "calendars": []})
    assert state["calendars"] == []
    state = store.apply({"revision": state["revision"], "calendars": [new_ics()]})
    assert [c["name"] for c in state["calendars"]] == ["Soccer"]


# ------------------------------------------------------------------ concurrency, urls, settings


def test_stale_revision_is_rejected(store: ConfigStore, admin_project: AdminPaths) -> None:
    state = store.state()
    admin_project.env.write_text("# edited by hand\n", encoding="utf-8")
    with pytest.raises(RevisionConflict):
        store.apply({"revision": state["revision"], "calendars": calendars_payload(state)})


def test_second_save_leaves_a_backup_of_the_previous_file(store: ConfigStore, admin_project: AdminPaths) -> None:
    state = store.state()
    state = store.apply({"revision": state["revision"], "calendars": calendars_payload(state, new_ics())})
    first = admin_project.config.read_text(encoding="utf-8")
    calendars = calendars_payload(state)
    calendars[0]["emoji"] = "🏠"
    store.apply({"revision": state["revision"], "calendars": calendars})
    assert admin_project.config.with_name("config.yaml.bak").read_text(encoding="utf-8") == first
    assert stat.S_IMODE(admin_project.env.with_name(".env.bak").stat().st_mode) & 0o077 == 0


@pytest.mark.parametrize("url", ["https://a.example/x.ics", "webcal://a.example/x.ics", "http://127.0.0.1:9/x.ics"])
def test_valid_feed_urls(url: str) -> None:
    assert validate_feed_url(f"  {url} ") == url


@pytest.mark.parametrize("url", ["", "http://a.example/x.ics", "https://", "javascript:alert(1)", "https://a b.example", "x" * 3000])
def test_invalid_feed_urls_never_echo_the_value(url: str) -> None:
    with pytest.raises(StoreError) as caught:
        validate_feed_url(url)
    assert url.strip() not in str(caught.value) or url.strip() == ""


def test_feed_test_inputs_use_saved_url_without_exposing_it(store: ConfigStore) -> None:
    state = store.state()
    state = store.apply({"revision": state["revision"], "calendars": calendars_payload(state, new_ics())})
    calendar, timezone_name, _agent, _mode = store.feed_test_inputs(2, None)
    assert calendar.url.get_secret_value() == FEED and FEED not in repr(calendar)
    assert timezone_name == "America/Chicago"
    with pytest.raises(StoreError, match="Enter a feed URL"):
        store.feed_test_inputs(None, None)
    with pytest.raises(StoreError, match="Only ICS"):
        store.feed_test_inputs(1, None)


def test_admin_settings_defaults_and_overrides(store: ConfigStore, admin_project: AdminPaths) -> None:
    assert store.admin_settings().enabled is False and store.admin_settings().port == 8081
    admin_project.config.write_text(
        admin_project.example.read_text(encoding="utf-8").replace("enabled: false\n  port: 8081", "enabled: true\n  port: 9000"),
        encoding="utf-8",
    )
    assert store.admin_settings().enabled is True and store.admin_settings().port == 9000
    admin_project.config.write_text("not: [valid", encoding="utf-8")
    assert store.admin_settings().port == 8081


def test_admin_port_must_not_collide_with_display_port(admin_project: AdminPaths) -> None:
    broken = admin_project.example.read_text(encoding="utf-8").replace("port: 8081", "port: 8080")
    admin_project.config.write_text(broken, encoding="utf-8")
    with pytest.raises(ConfigError, match="admin.port must differ"):
        load_config(config_path=admin_project.config, colors_path=admin_project.palette, env_path=admin_project.env)
