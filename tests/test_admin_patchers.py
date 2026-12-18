"""Comment-preserving YAML and .env editing used by the admin page."""

from __future__ import annotations

import copy
from pathlib import Path

import pytest
import yaml

from dashboard.admin.envfile import EnvValueError, env_keys, patch_env
from dashboard.admin.yaml_patch import YamlPatchError, patch_yaml

PROJECT_ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = (PROJECT_ROOT / "config" / "config.example.yaml").read_text(encoding="utf-8")


def comment_lines(text: str) -> list[str]:
    """Return every stripped comment-only line."""
    return [line.strip() for line in text.splitlines() if line.strip().startswith("#")]


def edited(text: str, change, **kwargs) -> str:
    """Apply ``change`` to the parsed data and patch the text to match."""
    data = yaml.safe_load(text)
    change(data)
    result = patch_yaml(text, data, **kwargs)
    assert yaml.safe_load(result) == data
    return result


def test_noop_returns_identical_text() -> None:
    assert patch_yaml(EXAMPLE, yaml.safe_load(EXAMPLE)) == EXAMPLE


def test_scalar_change_keeps_trailing_comment_and_quotes() -> None:
    text = 'a:\n  start: "21:00"  # evening\n  other: 1\n'
    result = edited(text, lambda d: d["a"].update(start="22:30"))
    assert result == 'a:\n  start: "22:30"  # evening\n  other: 1\n'


def test_values_that_need_quoting_are_quoted() -> None:
    text = "a: x\nb: y\nc: z\nd: w\n"

    def change(data) -> None:
        data.update(a="21:00", b="yes", c="Valentine's Day", d="12")

    result = edited(text, change)
    assert yaml.safe_load(result) == {"a": "21:00", "b": "yes", "c": "Valentine's Day", "d": "12"}


def test_types_round_trip() -> None:
    text = "a: 1\nb: true\nc: null\nd: 1.5\n"
    result = edited(text, lambda d: d.update(a=2, b=False, c="x", d=-87.6298))
    assert yaml.safe_load(result) == {"a": 2, "b": False, "c": "x", "d": -87.6298}


def test_bool_is_not_confused_with_int() -> None:
    result = edited("a: 1\n", lambda d: d.update(a=True))
    assert yaml.safe_load(result)["a"] is True


def test_add_key_to_item_and_mapping() -> None:
    result = edited(EXAMPLE, lambda d: d["calendars"][0].update(refresh_minutes=15))
    assert "    refresh_minutes: 15" in result
    assert comment_lines(result) == comment_lines(EXAMPLE)


def test_delete_key_removes_comment_above_it() -> None:
    text = "a: 1\n# explains b\nb: 2\nc: 3\n"
    result = edited(text, lambda d: d.pop("b"))
    assert result == "a: 1\nc: 3\n"


def test_example_round_trip_preserves_every_comment() -> None:
    def change(data) -> None:
        data["display"]["timezone"] = "America/New_York"
        data["display"]["night_theme"]["start"] = "20:15"
        data["calendar_view"]["max_weeks"] = 5
        data["weather"]["lat"] = 40.7128
        data["weather"]["lon"] = -74.006
        data["calendars"][0]["color"] = "teal"
        data["calendars"][0]["enabled"] = True
        data["calendars"][1]["exclude"] = ["Valentine's Day", "Halloween"]
        data["calendars"][1]["emoji"] = "🎆"

    result = edited(EXAMPLE, change)
    assert comment_lines(result) == comment_lines(EXAMPLE)
    assert '"Valentine\'s Day"' in result


def test_append_calendar_keeps_comments_in_place() -> None:
    new_calendar = {"name": "Soccer", "type": "ics", "url_env_var": "SOCCER_URL", "color": "green", "enabled": True}

    def change(data) -> None:
        data["calendars"].append(new_calendar)

    result = edited(EXAMPLE, change, origins={("calendars",): [0, 1, None]})
    assert comment_lines(result) == comment_lines(EXAMPLE)
    soccer = result.index("name: Soccer")
    assert result.index("name: US Holidays") < soccer < result.index("calendar_view:")
    assert result.index("# The page shows as many weeks") > soccer


def test_remove_calendar_takes_its_own_comments_only() -> None:
    def change(data) -> None:
        del data["calendars"][0]

    result = edited(EXAMPLE, change, origins={("calendars",): [1]})
    assert "# Enable this calendar after adding HOME_CALENDAR_URL" not in result
    assert "# Built-in US holidays" in result
    assert "# Optional emoji shown" not in result
    assert "# The page shows as many weeks" in result


def test_remove_every_calendar_then_add_again() -> None:
    emptied = edited(EXAMPLE, lambda d: d.update(calendars=[]), origins={("calendars",): []})
    assert "calendars: []" in emptied
    new_calendar = {"name": "Home", "type": "ics", "url_env_var": "HOME_URL", "color": "blue", "enabled": True}
    refilled = edited(emptied, lambda d: d.update(calendars=[new_calendar]), origins={("calendars",): [None]})
    assert yaml.safe_load(refilled)["calendars"] == [new_calendar]
    assert refilled.count("calendar_view:") == 1
    assert refilled.index("name: Home") < refilled.index("calendar_view:")


def test_reordering_is_rejected() -> None:
    data = yaml.safe_load(EXAMPLE)
    data["calendars"].reverse()
    with pytest.raises(YamlPatchError):
        patch_yaml(EXAMPLE, data, origins={("calendars",): [1, 0]})


def test_crlf_files_keep_crlf() -> None:
    text = EXAMPLE.replace("\n", "\r\n")

    def change(data) -> None:
        data["calendars"].append({"name": "X", "type": "us_holidays", "color": "slate"})
        data["display"]["time_format"] = "24h"

    result = edited(text, change, origins={("calendars",): [0, 1, None]})
    assert "\r\n" in result
    assert "\n" not in result.replace("\r\n", "")


def test_file_without_trailing_newline() -> None:
    result = edited("a:\n  b: 1", lambda d: d["a"].update(c=2))
    assert yaml.safe_load(result) == {"a": {"b": 1, "c": 2}}


def test_comment_only_file_gains_entries_below_header() -> None:
    header = "# Custom colors\n\n"
    result = patch_yaml(header, {"mint": {"bg": "#112233", "fg": "#FFFFFF"}})
    assert result.startswith(header)
    assert yaml.safe_load(result) == {"mint": {"bg": "#112233", "fg": "#FFFFFF"}}


def test_palette_add_edit_delete_keep_header_and_other_comments() -> None:
    text = "# Custom colors\n\n# my favourite\nmint:\n  bg: \"#112233\"\n  fg: \"#FFFFFF\"\nrose:\n  bg: \"#AA0000\"\n  fg: \"#FFFFFF\"\n"

    def change(data) -> None:
        data["mint"]["bg"] = "#223344"
        data["plum"] = {"bg": "#552255", "fg": "#FFFFFF"}
        del data["rose"]

    result = edited(text, change)
    assert result.startswith("# Custom colors\n\n# my favourite\nmint:")
    assert "rose" not in result


def test_deleting_first_entry_keeps_file_header() -> None:
    text = "# Header\nmint:\n  bg: x\nrose:\n  bg: y\n"
    result = edited(text, lambda d: d.pop("mint"))
    assert result == "# Header\nrose:\n  bg: y\n"


def test_deleting_last_entry_leaves_header_only() -> None:
    result = patch_yaml("# Header\nmint:\n  bg: x\n", {})
    assert result == "# Header\n"


def test_emoji_and_unicode_survive() -> None:
    result = edited(EXAMPLE, lambda d: d["calendars"][1].update(emoji="⚽"))
    assert 'emoji: "⚽"' in result


def test_aliases_are_rejected() -> None:
    with pytest.raises(YamlPatchError):
        patch_yaml("a: &x 1\nb: *x\n", {"a": 2, "b": 2})


def test_invalid_yaml_is_rejected() -> None:
    with pytest.raises(YamlPatchError):
        patch_yaml("a: [unclosed\n", {"a": 1})


def test_new_item_with_many_types() -> None:
    item = {"name": "Kids", "type": "ics", "url_env_var": "KIDS_URL", "color": "pink", "enabled": False,
            "emoji": None, "my_email": "a@b.example", "show_declined": False, "show_tentative": True,
            "refresh_minutes": 10}

    def change(data) -> None:
        data["calendars"].append(copy.deepcopy(item))

    result = edited(EXAMPLE, change, origins={("calendars",): [0, 1, None]})
    assert yaml.safe_load(result)["calendars"][2] == item


# ---------------------------------------------------------------------------- .env


def test_env_set_new_and_existing_preserves_comments_and_order() -> None:
    text = "# secrets\nA=1\n\nB='old value' # note\nC=3\n"
    result = patch_env(text, {"B": "https://x.example/cal.ics?a=1&b=2", "D": "4"})
    assert result == "# secrets\nA=1\n\nB=https://x.example/cal.ics?a=1&b=2 # note\nC=3\nD=4\n"


def test_env_quotes_values_that_need_it() -> None:
    assert patch_env("", {"A": "has space # hash"}) == "A='has space # hash'\n"


def test_env_remove_variable() -> None:
    assert patch_env("A=1\n# keep\nB=2\n", {"A": None}) == "# keep\nB=2\n"


def test_env_missing_trailing_newline_and_crlf() -> None:
    assert patch_env("A=1", {"B": "2"}) == "A=1\nB=2\n"
    assert patch_env("A=1\r\n", {"B": "2"}) == "A=1\r\nB=2\r\n"


@pytest.mark.parametrize("value", ["", "two\nlines", "a${B}", "it's # not safe", "back\\\\slash"])
def test_env_rejects_unsafe_values(value: str) -> None:
    with pytest.raises(EnvValueError):
        patch_env("", {"A": value})


def test_env_rejects_bad_names() -> None:
    with pytest.raises(EnvValueError):
        patch_env("", {"bad name": "1"})


def test_env_keys_reports_names_only() -> None:
    assert env_keys("# c\nA=1\nB=\nexport C='x'\nD=''\n") == {"A", "C"}
