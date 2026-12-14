"""Built-in US holiday calendar: pure Python, no network, no extra dependency."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from typing import Callable
from zoneinfo import ZoneInfo

from dashboard.config import CalendarConfig
from dashboard.models import Event, SourceStatus
from dashboard.sources.base import CalendarSource


def nth_weekday(year: int, month: int, weekday: int, n: int) -> date:
    """Return the nth (1-based) given weekday of a month; Monday is 0."""
    first = date(year, month, 1)
    offset = (weekday - first.weekday()) % 7
    return first + timedelta(days=offset + 7 * (n - 1))


def last_weekday(year: int, month: int, weekday: int) -> date:
    """Return the last given weekday of a month; Monday is 0."""
    following = date(year + (month == 12), (month % 12) + 1, 1)
    last_day = following - timedelta(days=1)
    return last_day - timedelta(days=(last_day.weekday() - weekday) % 7)


def easter_sunday(year: int) -> date:
    """Return Western Easter Sunday using the anonymous Gregorian algorithm."""
    a = year % 19
    b, c = divmod(year, 100)
    d, e = divmod(b, 4)
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    weekday_offset = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * weekday_offset) // 451
    month, day = divmod(h + weekday_offset - 7 * m + 114, 31)
    return date(year, month, day + 1)


MONDAY, THURSDAY, SUNDAY = 0, 3, 6


@dataclass(frozen=True)
class _Holiday:
    name: str
    resolve: Callable[[int], date]


def _fixed(month: int, day: int) -> Callable[[int], date]:
    return lambda year: date(year, month, day)


HOLIDAYS: tuple[_Holiday, ...] = (
    _Holiday("🍾 New Year's Day", _fixed(1, 1)),
    _Holiday("✝️ Martin Luther King Jr. Day", lambda y: nth_weekday(y, 1, MONDAY, 3)),
    _Holiday("💘 Valentine's Day", _fixed(2, 14)),
    _Holiday("🗽 Presidents' Day", lambda y: nth_weekday(y, 2, MONDAY, 3)),
    _Holiday("🍀 St. Patrick's Day", _fixed(3, 17)),
    _Holiday("🐰 Easter", easter_sunday),
    _Holiday("🤰 Mother's Day", lambda y: nth_weekday(y, 5, SUNDAY, 2)),
    _Holiday("🎖 Memorial Day", lambda y: last_weekday(y, 5, MONDAY)),
    _Holiday("👨‍🍼 Father's Day", lambda y: nth_weekday(y, 6, SUNDAY, 3)),
    _Holiday("⛓️‍💥 Juneteenth", _fixed(6, 19)),
    _Holiday("🎆 Independence Day", _fixed(7, 4)),
    _Holiday("🗽 Labor Day", lambda y: nth_weekday(y, 9, MONDAY, 1)),
    _Holiday("🎃 Halloween", _fixed(10, 31)),
    _Holiday("🎖 Veterans Day", _fixed(11, 11)),
    _Holiday("🦃 Thanksgiving", lambda y: nth_weekday(y, 11, THURSDAY, 4)),
    _Holiday("🎄 Christmas Eve", _fixed(12, 24)),
    _Holiday("🎅 Christmas Day", _fixed(12, 25)),
    _Holiday("🍾 New Year's Eve", _fixed(12, 31)),
)


def holidays_between(start: date, end: date, *, exclude: frozenset[str] = frozenset()) -> list[tuple[date, str]]:
    """Return (date, name) for holidays whose date falls in [start, end], sorted by date."""
    excluded = {name.casefold() for name in exclude}
    found: list[tuple[date, str]] = []
    for year in range(start.year, end.year + 1):
        for holiday in HOLIDAYS:
            if holiday.name.casefold() in excluded:
                continue
            holiday_date = holiday.resolve(year)
            if start <= holiday_date <= end:
                found.append((holiday_date, holiday.name))
    return sorted(found)


class UsHolidaysSource(CalendarSource):
    """Emit US holidays as all-day events on their actual dates (no observed-day shifting)."""

    def __init__(self, config: CalendarConfig, *, timezone_name: str) -> None:
        """Create the source for one configured holiday calendar."""
        self.config = config
        self.timezone = ZoneInfo(timezone_name)
        self._exclude = frozenset(config.exclude)
        self._status = SourceStatus(
            id=config.source_id,
            name=config.name,
            kind="calendar",
            state="error",
            last_success=None,
            message="Calendar has not been fetched yet.",
        )

    @property
    def status(self) -> SourceStatus:
        """Return the latest URL-free source status."""
        return self._status

    def fetch_events(self, *, start: datetime, end: datetime, now: datetime) -> list[Event]:
        """Return holiday events overlapping the requested window."""
        if end <= start:
            raise ValueError("end must be later than start")
        first = start.astimezone(self.timezone).date()
        last = (end.astimezone(self.timezone) - timedelta(microseconds=1)).date()
        events = []
        for holiday_date, name in holidays_between(first, last, exclude=self._exclude):
            day_start = datetime.combine(holiday_date, time.min, tzinfo=self.timezone)
            events.append(
                Event(
                    uid=f"us-holiday-{self.config.source_id}-{holiday_date.isoformat()}-{name}",
                    calendar_name=self.config.name,
                    color=self.config.color,
                    title=name,
                    start=day_start,
                    end=day_start + timedelta(days=1),
                    all_day=True,
                    location=None,
                    description_short=None,
                    status="normal",
                    pinned=True,
                )
            )
        self._status = SourceStatus(
            id=self.config.source_id,
            name=self.config.name,
            kind="calendar",
            state="ok",
            last_success=now,
            message=None,
        )
        return events
