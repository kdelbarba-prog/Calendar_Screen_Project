"""Factory that creates the right calendar source for a configured calendar type."""

from __future__ import annotations

from dashboard.config import CalendarConfig
from dashboard.location import LocationMode
from dashboard.sources.base import CalendarSource
from dashboard.sources.ics import DEFAULT_USER_AGENT, IcsCalendarSource
from dashboard.sources.us_holidays import UsHolidaysSource


def create_calendar_source(
    config: CalendarConfig,
    *,
    timezone_name: str,
    user_agent: str = DEFAULT_USER_AGENT,
    location_mode: LocationMode = "city",
) -> CalendarSource:
    """Create the source implementation selected by ``config.type``."""
    if config.type == "us_holidays":
        return UsHolidaysSource(config, timezone_name=timezone_name)
    return IcsCalendarSource(
        config,
        timezone_name=timezone_name,
        user_agent=user_agent,
        location_mode=location_mode,
    )
