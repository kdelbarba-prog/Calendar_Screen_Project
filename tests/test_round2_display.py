"""Display, emoji, config, and weather-rounding behavior added in the second refinement round."""

from __future__ import annotations

import json
import re
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from pydantic import ValidationError

from dashboard.config import CalendarConfig, ConfigError, load_config
from dashboard.models import DashboardData, Event
from dashboard.renderer import client_options_for, render_output, render_page
from dashboard.services.month_layout import layout_calendar
from dashboard.sources.weather_common import round_snapshot, whole_degrees

PROJECT_ROOT = Path(__file__).resolve().parents[1]
SAMPLE_PATH = PROJECT_ROOT / "tests" / "fixtures" / "sample_data.json"
EXAMPLE_CONFIG = PROJECT_ROOT / "config" / "config.example.yaml"
CHICAGO = ZoneInfo("America/Chicago")


@pytest.fixture
def sample_data() -> DashboardData:
    return DashboardData.model_validate_json(SAMPLE_PATH.read_text(encoding="utf-8"))


def _week_html(html: str, index: int) -> str:
    sections = re.split(r'(?=<section class="week-grid")', html)[1:]
    return sections[index].split("</section>", 1)[0]


# --- day cells: same look with or without bars --------------------------------------------------


def test_every_week_spells_out_grid_rows_and_full_height_backgrounds(sample_data: DashboardData) -> None:
    """A week with zero bar lanes must still be valid, full-height, and divider-complete."""
    payload = sample_data.model_dump(mode="json")
    payload["calendar"]["weeks"][1]["lanes"] = 0
    payload["calendar"]["weeks"][1]["bars"] = []
    html = render_page(DashboardData.model_validate(payload))

    with_bars = _week_html(html, 0)
    without_bars = _week_html(html, 1)
    assert "repeat(" not in html
    assert re.search(r"grid-template-rows: var\(--date-row-height\) auto var\(--lane-height\) 1fr;", with_bars)
    assert re.search(r"grid-template-rows: var\(--date-row-height\) auto 1fr;", without_bars)
    assert with_bars.count("grid-row: 1 / span 4;") == 7  # date, holiday, 1 lane, chip row
    assert without_bars.count("grid-row: 1 / span 3;") == 7  # date, holiday, chip row
    assert "grid-row: 1 / -1" not in html


def test_day_color_changes_only_with_the_month(sample_data: DashboardData) -> None:
    """Odd months get the alternate tint; bars never alter day backgrounds."""
    html = render_page(sample_data)
    first_week = _week_html(html, 0)  # Nov 1 - Nov 7: all November (odd)
    assert first_week.count("day-background month-odd") == 7
    assert "month-even" not in first_week

    payload = sample_data.model_dump(mode="json")
    payload["calendar"]["weeks"][0]["start"] = "2026-12-27"
    for offset, day in enumerate(payload["calendar"]["weeks"][0]["days"]):
        day["date"] = date.fromordinal(date(2026, 12, 27).toordinal() + offset).isoformat()
    mixed = _week_html(render_page(DashboardData.model_validate(payload)), 0)
    assert mixed.count("day-background month-even") == 5  # Dec 27-31
    assert mixed.count("day-background month-odd") == 2  # Jan 1-2

    css = (PROJECT_ROOT / "static" / "dashboard.css").read_text(encoding="utf-8")
    assert ":nth-child(even)" not in css  # no more column striping
    assert ".day-background.month-odd" in css and "--day-bg-alt" in css


# --- fill the zone ------------------------------------------------------------------------------


def test_page_fits_stretches_and_trims_weeks() -> None:
    css = (PROJECT_ROOT / "static" / "dashboard.css").read_text(encoding="utf-8")
    script = (PROJECT_ROOT / "static" / "dashboard.js").read_text(encoding="utf-8")
    assert "flex: 1 0 auto" in css
    assert ".is-measuring .week-grid" in css
    assert 'classList.add("is-measuring")' in script and 'classList.remove("is-measuring")' in script
    assert "Math.max(1, Number(config.minWeeks) || 1)" in script  # honours calendar_view.min_weeks
    assert "trimOneChip" in script and ".event-chip.is-trimmed" in css


def test_client_config_carries_min_weeks_clock_options_and_is_polled(
    tmp_path: Path, sample_data: DashboardData
) -> None:
    config = load_config(config_path=EXAMPLE_CONFIG)
    state = tmp_path / "state.json"
    state.write_text(sample_data.model_dump_json(), encoding="utf-8")
    output = tmp_path / "output"

    render_output(state, output, backgrounds_enabled=False, client_options=client_options_for(config))

    client = json.loads((output / "client.json").read_text(encoding="utf-8"))
    assert client["minWeeks"] == config.calendar_view.min_weeks == 4
    assert client["clockSeconds"] is True and client["hour12"] is True
    assert client["backgrounds"] == []
    assert "client.json" in (PROJECT_ROOT / "static" / "dashboard.js").read_text(encoding="utf-8")
    assert f'"minWeeks":{client["minWeeks"]}' in (output / "index.html").read_text(encoding="utf-8")


def test_month_background_folder_is_used_when_rendering(tmp_path: Path, sample_data: DashboardData) -> None:
    from PIL import Image

    root = tmp_path / "bg"
    (root / "dec").mkdir(parents=True)
    (root / "jan").mkdir()
    Image.new("RGB", (200, 100)).save(root / "base.png")
    Image.new("RGB", (200, 100)).save(root / "dec" / "winter.png")
    Image.new("RGB", (200, 100)).save(root / "jan" / "newyear.png")
    state = tmp_path / "state.json"
    state.write_text(sample_data.model_dump_json(), encoding="utf-8")

    render_output(state, tmp_path / "o1", backgrounds_path=root, today=date(2026, 12, 13))
    render_output(state, tmp_path / "o2", backgrounds_path=root, today=date(2027, 1, 1))

    december = json.loads((tmp_path / "o1" / "client.json").read_text(encoding="utf-8"))["backgrounds"]
    january = json.loads((tmp_path / "o2" / "client.json").read_text(encoding="utf-8"))["backgrounds"]
    assert sorted(Path(url).name.split("-")[0] for url in december) == ["base", "winter"]
    assert sorted(Path(url).name.split("-")[0] for url in january) == ["base", "newyear"]


# --- clock suffix -------------------------------------------------------------------------------


def test_clock_keeps_am_pm_in_its_own_smaller_span() -> None:
    css = (PROJECT_ROOT / "static" / "dashboard.css").read_text(encoding="utf-8")
    script = (PROJECT_ROOT / "static" / "dashboard.js").read_text(encoding="utf-8")
    suffix_styles = css.split(".clock .ampm {", 1)[1].split("}", 1)[0]
    assert "font-size: 0.4em" in suffix_styles
    assert 'element("span", "ampm", "")' in script
    assert 'pick("dayPeriod")' in script
    assert "hour12 ? " in script  # 24h mode shows no suffix
    assert "textContent = new Intl.DateTimeFormat" not in script  # no whole-clock text overwrite


# --- whole-number weather -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "expected"),
    [(54.9, 55.0), (37.1, 37.0), (0.5, 1.0), (-0.4, 0.0), (41.5, 42.0), (None, None)],
)
def test_whole_degrees_rounds_half_up(value: float | None, expected: float | None) -> None:
    assert whole_degrees(value) == expected


def test_round_snapshot_rounds_every_displayed_temperature(sample_data: DashboardData) -> None:
    weather = sample_data.weather.model_copy(
        update={
            "current": sample_data.weather.current.model_copy(update={"temp": 48.2, "feels_like": 45.1}),
            "today": sample_data.weather.today.model_copy(update={"hi": 54.9, "lo": 37.1}),
            "hourly": [sample_data.weather.hourly[0].model_copy(update={"temp": 42.6})],
            "daily": [sample_data.weather.daily[0].model_copy(update={"hi": 30.7, "lo": 22.3})],
        }
    )
    rounded = round_snapshot(weather)
    assert (rounded.current.temp, rounded.current.feels_like) == (48.0, 45.0)
    assert (rounded.today.hi, rounded.today.lo) == (55.0, 37.0)
    assert rounded.hourly[0].temp == 43.0
    assert (rounded.daily[0].hi, rounded.daily[0].lo) == (31.0, 22.0)


def test_template_and_script_show_whole_degrees_even_for_old_cached_decimals(
    sample_data: DashboardData,
) -> None:
    payload = sample_data.model_dump(mode="json")
    payload["weather"]["today"].update(hi=54.9, lo=37.1)
    payload["weather"]["daily"][0].update(hi=30.7, lo=22.3)
    html = render_page(DashboardData.model_validate(payload))
    assert "Today 55° / 37°" in html
    assert "54.9" not in html and "37.1" not in html and "30.7" not in html
    assert "const hi = whole(weather.today.hi)" in (PROJECT_ROOT / "static" / "dashboard.js").read_text(
        encoding="utf-8"
    )


# --- emoji prefix -------------------------------------------------------------------------------


def _event(title: str, calendar: str, color: str, day: int = 10) -> Event:
    return Event(
        calendar_name=calendar,
        color=color,
        title=title,
        start=datetime(2026, 11, day, 9, tzinfo=CHICAGO),
        end=datetime(2026, 11, day, 10, tzinfo=CHICAGO),
        all_day=False,
        location=None,
        description_short=None,
        status="normal",
    )


def _titles(view) -> list[str]:  # type: ignore[no-untyped-def]
    return [chip.title for week in view.weeks for day in week.days for chip in day.chips]


def test_emoji_prefixes_only_the_configured_calendar() -> None:
    view = layout_calendar(
        [_event("Practice", "Soccer", "teal"), _event("Dentist", "Family", "blue", 11)],
        today=date(2026, 11, 8),
        timezone_name="America/Chicago",
        max_weeks=2,
        min_weeks=2,
        emoji_by_calendar={"Soccer": "⚽"},
    )
    assert sorted(_titles(view)) == ["Dentist", "⚽ Practice"]


def test_truncation_shortens_the_title_never_the_emoji() -> None:
    long_title = "A very long soccer tournament title that must be shortened"
    view = layout_calendar(
        [_event(long_title, "Soccer", "teal")],
        today=date(2026, 11, 8),
        timezone_name="America/Chicago",
        max_weeks=2,
        min_weeks=2,
        max_title_chars=20,
        emoji_by_calendar={"Soccer": "🇺🇸"},
    )
    (title,) = _titles(view)
    assert title.startswith("🇺🇸 ")  # the two-code-point flag stays whole
    assert title.endswith("...") and len(title) - len("🇺🇸 ") <= 18


def test_no_emoji_map_changes_nothing() -> None:
    kwargs = dict(today=date(2026, 11, 8), timezone_name="America/Chicago", max_weeks=2, min_weeks=2)
    events = [_event("Practice", "Soccer", "teal")]
    assert _titles(layout_calendar(events, **kwargs)) == ["Practice"]  # type: ignore[arg-type]
    assert _titles(layout_calendar(events, emoji_by_calendar={}, **kwargs)) == ["Practice"]  # type: ignore[arg-type]


def test_font_stack_includes_emoji_fonts() -> None:
    css = (PROJECT_ROOT / "static" / "dashboard.css").read_text(encoding="utf-8")
    for font in ("Noto Color Emoji", "Segoe UI Emoji", "Apple Color Emoji"):
        assert font in css


# --- config -------------------------------------------------------------------------------------


def test_emoji_is_validated_and_blank_means_none() -> None:
    assert CalendarConfig(name="A", url_env_var="A_URL", color="blue", emoji=" ⚽ ").emoji == "⚽"
    assert CalendarConfig(name="A", url_env_var="A_URL", color="blue", emoji="  ").emoji is None
    with pytest.raises(ValidationError, match="at most 8"):
        CalendarConfig(name="A", url_env_var="A_URL", color="blue", emoji="x" * 9)


def test_ics_needs_a_url_variable_but_holidays_do_not() -> None:
    with pytest.raises(ValidationError, match="url_env_var is required"):
        CalendarConfig(name="A", color="blue")
    holidays = CalendarConfig(name="US Holidays", type="us_holidays", color="slate")
    assert holidays.url_env_var is None and holidays.source_id == "us_holidays_us_holidays"
    assert CalendarConfig(name="A", url_env_var="MY_URL", color="blue").source_id == "my_url"
    with pytest.raises(ValidationError, match="only supported for type 'us_holidays'"):
        CalendarConfig(name="A", url_env_var="A_URL", color="blue", exclude=["Easter"])


def test_yaml_with_emoji_loads_regardless_of_platform_encoding(tmp_path: Path) -> None:
    config_file = tmp_path / "config.yaml"
    config_file.write_text(
        "weather: {lat: 41.9, lon: -88.1, user_agent: test}\n"
        "calendars:\n"
        "  - {name: Soccer, type: us_holidays, color: slate, emoji: '⚽', exclude: [Easter]}\n",
        encoding="utf-8",
    )
    config = load_config(config_path=config_file, env_path=tmp_path / ".env")
    assert config.calendars[0].emoji == "⚽"
    assert config.backgrounds.month_folders is True


def test_unknown_palette_color_is_still_rejected_for_builtin_calendars(tmp_path: Path) -> None:
    config_file = tmp_path / "config.yaml"
    config_file.write_text(
        "weather: {lat: 1, lon: 1, user_agent: test}\n"
        "calendars:\n  - {name: H, type: us_holidays, color: nope}\n",
        encoding="utf-8",
    )
    with pytest.raises(ConfigError, match="unknown palette name"):
        load_config(config_path=config_file, env_path=tmp_path / ".env")


def test_static_urls_change_when_css_or_js_changes(
    tmp_path: Path, sample_data: DashboardData, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Long-cached static files must get a new URL whenever their contents change."""
    import shutil

    from dashboard import renderer

    static = tmp_path / "static"
    shutil.copytree(PROJECT_ROOT / "static", static)
    monkeypatch.setattr(renderer, "STATIC_DIRECTORY", static)
    state = tmp_path / "state.json"
    state.write_text(sample_data.model_dump_json(), encoding="utf-8")

    def render_and_read(name: str) -> str:
        render_output(state, tmp_path / name, backgrounds_enabled=False)
        return (tmp_path / name / "index.html").read_text(encoding="utf-8")

    first = render_and_read("one")
    again = render_and_read("two")
    (static / "dashboard.css").write_text(
        (static / "dashboard.css").read_text(encoding="utf-8") + "\n/* edit */\n", encoding="utf-8"
    )
    changed = render_and_read("three")

    css_url = re.compile(r'static/dashboard\.css\?v=([0-9a-f]{10})')
    js_url = re.compile(r'static/dashboard\.js\?v=([0-9a-f]{10})')
    assert css_url.search(first) and js_url.search(first)
    assert css_url.search(first).group(1) == css_url.search(again).group(1)
    assert css_url.search(first).group(1) != css_url.search(changed).group(1)


def test_chips_move_up_on_days_a_bar_does_not_cross(sample_data: DashboardData) -> None:
    """Chips start under the lowest bar covering that day, or under the date row if none does."""
    payload = sample_data.model_dump(mode="json")
    week = payload["calendar"]["weeks"][0]
    week["lanes"] = 1
    week["bars"] = [
        {**(week["bars"][0] if week["bars"] else {}), "lane": 0, "col_start": 0, "col_span": 2}
    ]
    if len(week["bars"][0]) < 8:
        pytest.skip("fixture has no bar to copy fields from")
    html = _week_html(render_page(DashboardData.model_validate(payload)), 0)
    cells = re.findall(r'class="chip-cell" style="grid-column: (\d); grid-row: ([^;]+);', html)
    rows = {int(col): row for col, row in cells}
    assert rows[1] == rows[2] == "4 / 5"  # covered by the bar: below lane 0
    assert all(rows[col] == "3 / 5" for col in range(3, 8))  # free: straight under the date row

    js = (PROJECT_ROOT / "static" / "dashboard.js").read_text(encoding="utf-8")
    assert "bar.lane + 4" in js and "laneCount + 4" in js


def test_pinned_holiday_chips_sit_above_bars(sample_data: DashboardData) -> None:
    """Holiday (pinned) chips get their own row between the date row and the bar lanes."""
    payload = sample_data.model_dump(mode="json")
    week = payload["calendar"]["weeks"][0]
    week["lanes"] = 1
    week["bars"] = [{**week["bars"][0], "lane": 0, "col_start": 0, "col_span": 7}]
    day = week["days"][2]
    day["chips"] = [
        {**day["chips"][0], "title": "Holiday X", "pinned": True},
        {**day["chips"][0], "title": "Plain Y", "pinned": False},
    ] if day["chips"] else [
        {"id": "h", "title": "Holiday X", "time_label": "", "location": None,
         "calendar": "blue", "status": "normal", "pinned": True},
        {"id": "p", "title": "Plain Y", "time_label": "", "location": None,
         "calendar": "blue", "status": "normal", "pinned": False},
    ]
    html = _week_html(render_page(DashboardData.model_validate(payload)), 0)
    holiday = re.search(r'class="holiday-cell" style="grid-column: 3; grid-row: 2;">(.*?)</div>\s*</div>', html, re.S)
    assert holiday and "Holiday X" in holiday.group(1) and "Plain Y" not in holiday.group(1)
    assert html.count('class="holiday-cell"') == 1
    assert 'grid-column: 3; grid-row: 4 / 5;' in html  # chips below the full-week bar
    assert "Plain Y" in html.split('grid-row: 4 / 5;', 1)[1]
