"""Built-in US holiday calendar: rule table, exclusions, and source behavior."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from dashboard.config import CalendarConfig
from dashboard.services.agenda import classify_event
from dashboard.sources.calendars import create_calendar_source
from dashboard.sources.us_holidays import (
    UsHolidaysSource,
    easter_sunday,
    holidays_between,
    last_weekday,
    nth_weekday,
)

CHICAGO = ZoneInfo("America/Chicago")
NOW = datetime(2026, 12, 12, 9, 0, tzinfo=CHICAGO)


def _calendar(**overrides: object) -> CalendarConfig:
    values = {"name": "US Holidays", "type": "us_holidays", "color": "slate", **overrides}
    return CalendarConfig.model_validate(values)


def _by_name(year: int) -> dict[str, date]:
    return {name: day for day, name in holidays_between(date(year, 1, 1), date(year, 12, 31))}


@pytest.mark.parametrize(
    ("year", "expected"),
    [(2024, date(2024, 3, 31)), (2025, date(2025, 4, 20)), (2026, date(2026, 4, 5)), (2027, date(2027, 3, 28))],
)
def test_easter_uses_the_gregorian_algorithm(year: int, expected: date) -> None:
    assert easter_sunday(year) == expected


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("New Year's Day", date(2026, 1, 1)),
        ("Martin Luther King Jr. Day", date(2026, 1, 19)),
        ("Presidents' Day", date(2026, 2, 16)),
        ("Easter", date(2026, 4, 5)),
        ("Mother's Day", date(2026, 5, 10)),
        ("Memorial Day", date(2026, 5, 25)),
        ("Father's Day", date(2026, 6, 21)),
        ("Juneteenth", date(2026, 6, 19)),
        ("Independence Day", date(2026, 7, 4)),
        ("Labor Day", date(2026, 9, 7)),
        ("Halloween", date(2026, 10, 31)),
        ("Veterans Day", date(2026, 11, 11)),
        ("Thanksgiving", date(2026, 11, 26)),
        ("Christmas Eve", date(2026, 12, 24)),
        ("Christmas Day", date(2026, 12, 25)),
        ("New Year's Eve", date(2026, 12, 31)),
    ],
)
def test_2026_holiday_dates(name: str, expected: date) -> None:
    assert _by_name(2026)[name] == expected


def test_2027_holiday_dates_and_complete_list() -> None:
    holidays = _by_name(2027)
    assert len(holidays) == 18
    assert holidays["Easter"] == date(2027, 3, 28)
    assert holidays["Thanksgiving"] == date(2027, 11, 25)
    assert holidays["Memorial Day"] == date(2027, 5, 31)
    assert holidays["Mother's Day"] == date(2027, 5, 9)


def test_weekday_helpers_handle_month_edges() -> None:
    assert nth_weekday(2026, 11, 3, 4) == date(2026, 11, 26)
    assert last_weekday(2026, 12, 0) == date(2026, 12, 28)  # December wraps into the next year internally
    assert last_weekday(2026, 5, 0) == date(2026, 5, 25)


def test_exclude_removes_named_holidays_case_insensitively() -> None:
    names = [name for _, name in holidays_between(date(2026, 1, 1), date(2026, 12, 31), exclude=frozenset({"valentine's day"}))]
    assert "Valentine's Day" not in names
    assert "Halloween" in names


def test_source_emits_all_day_events_with_calendar_color_and_stable_status() -> None:
    config = _calendar(color="slate", exclude=["Halloween"])
    source = create_calendar_source(config, timezone_name="America/Chicago")
    assert isinstance(source, UsHolidaysSource)
    assert source.status.state == "error"  # not fetched yet

    events = source.fetch_events(start=NOW, end=NOW + timedelta(days=30), now=NOW)

    assert [(event.title, event.start.date()) for event in events] == [
        ("Christmas Eve", date(2026, 12, 24)),
        ("Christmas Day", date(2026, 12, 25)),
        ("New Year's Eve", date(2026, 12, 31)),
        ("New Year's Day", date(2027, 1, 1)),
    ]
    assert all(event.all_day and event.color == "slate" for event in events)
    assert all(event.calendar_name == "US Holidays" and event.status == "normal" for event in events)
    assert all(classify_event(event, "America/Chicago") == "chip" for event in events)
    assert len({event.uid for event in events}) == len(events)
    assert source.status.state == "ok"
    assert source.status.id == "us_holidays_us_holidays"


def test_window_end_is_exclusive_of_the_following_day() -> None:
    config = _calendar()
    source = UsHolidaysSource(config, timezone_name="America/Chicago")
    start = datetime(2026, 12, 25, 0, 0, tzinfo=CHICAGO)
    events = source.fetch_events(start=start, end=start + timedelta(days=1), now=NOW)
    assert [event.title for event in events] == ["Christmas Day"]


def test_end_before_start_is_rejected() -> None:
    source = UsHolidaysSource(_calendar(), timezone_name="America/Chicago")
    with pytest.raises(ValueError):
        source.fetch_events(start=NOW, end=NOW, now=NOW)
