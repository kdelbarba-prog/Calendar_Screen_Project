"""Fetch a calendar feed once so the admin page can say whether it works."""

from __future__ import annotations

import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from dashboard.config import CalendarConfig

TEST_WINDOW_DAYS = 30
_URL = re.compile(r"(?i)\b(?:https?|webcal)://\S+")


def run_feed_test(
    calendar: CalendarConfig,
    timezone_name: str,
    user_agent: str,
    location_mode: str,
) -> dict[str, object]:
    """Fetch the next 30 days of events and report a short, URL-free result."""
    # Imported here so the admin page itself starts even if calendar libraries are broken.
    from dashboard.sources import CalendarSourceError, create_calendar_source

    now = datetime.now(ZoneInfo(timezone_name))
    try:
        source = create_calendar_source(
            calendar,
            timezone_name=timezone_name,
            user_agent=user_agent,
            location_mode=location_mode,
        )
        events = source.fetch_events(start=now, end=now + timedelta(days=TEST_WINDOW_DAYS), now=now)
    except CalendarSourceError as exc:
        return {"ok": False, "message": _URL.sub("[link hidden]", str(exc))[:300]}
    except Exception as exc:
        return {"ok": False, "message": f"The feed could not be read ({type(exc).__name__})."}
    return {
        "ok": True,
        "count": len(events),
        "message": f"Feed works: {len(events)} event(s) in the next {TEST_WINDOW_DAYS} days.",
    }
