"""Shared weather normalization helpers."""

from __future__ import annotations

import logging
import math
import re
from datetime import date, datetime, time
from typing import Any
from zoneinfo import ZoneInfo

from dashboard.models import (
    CurrentWeather,
    DailyForecast,
    HourlyForecast,
    TodayWeather,
    WeatherAlert,
    WeatherSnapshot,
)

logger = logging.getLogger(__name__)

ICON_KEYS = frozenset(
    {
        "clear_day",
        "clear_night",
        "clear",
        "partly_cloudy_day",
        "partly_cloudy_night",
        "partly_cloudy",
        "cloudy",
        "fog",
        "rain",
        "showers",
        "snow",
        "sleet",
        "thunderstorm",
        "windy",
        "unknown",
    }
)

_THUNDER = re.compile(r"thunder|t-?storm")
_SNOW = re.compile(r"snow|flurr|blizzard")
_LIQUID = re.compile(r"rain|drizzle|shower")
_ICE = re.compile(r"sleet|ice pellet|wintry|freezing (?:rain|drizzle)|\bhail\b")
_OBSCURED = re.compile(r"\b(?:fog|foggy|mist|haze|hazy|smoke|dust|sand|ash)\b")
_PARTLY = re.compile(r"partly (?:sunny|cloudy)|(?:few|scattered) clouds")
_CLOUDY = re.compile(r"cloudy|overcast|broken clouds")
_CLEAR = re.compile(r"clear|sunny|fair")
_WINDY = re.compile(r"wind|breez|blustery")
_SNOW_SHOWERS = re.compile(r"snow showers?")

_reported_unknown: set[str] = set()


def _classify(text: str) -> str:
    """Pick one icon family for provider wording.

    More significant weather wins over milder weather no matter where it appears in
    the text, so "Snow Showers" is snow (not rain), "Showers And Thunderstorms" is a
    thunderstorm, and "Partly Sunny" is partly cloudy (not clear). Rain mixed with
    snow, sleet, ice pellets, hail and freezing rain share the wintry-mix icon.
    """
    if _THUNDER.search(text):
        return "thunderstorm"
    text = _SNOW_SHOWERS.sub("snow", text)  # "snow showers" is snow, not rain showers
    has_snow = bool(_SNOW.search(text))
    has_liquid = bool(_LIQUID.search(text))
    if _ICE.search(text) or (has_snow and has_liquid):
        return "sleet"
    if has_snow:
        return "snow"
    if has_liquid:
        return "rain"
    if _OBSCURED.search(text):
        return "fog"
    if _PARTLY.search(text):
        return "partly_cloudy_day"
    if _CLOUDY.search(text):
        return "cloudy"
    if _CLEAR.search(text):
        return "clear_day"
    if _WINDY.search(text):
        return "windy"
    return "unknown"


def _apply_daylight(icon: str, is_day: bool) -> str:
    if not is_day:
        if icon in {"clear_day", "clear"}:
            return "clear_night"
        if icon in {"partly_cloudy_day", "partly_cloudy"}:
            return "partly_cloudy_night"
    elif icon == "clear":
        return "clear_day"
    elif icon == "partly_cloudy":
        return "partly_cloudy_day"
    return icon


def icon_for_condition(condition: str, *, is_day: bool = True) -> str:
    """Map provider wording to a shared icon key, including day/night variants."""
    normalized = condition.casefold().strip()
    icon = _classify(normalized)
    if icon == "unknown" and normalized and normalized != "unknown" and normalized not in _reported_unknown:
        _reported_unknown.add(normalized)
        logger.warning("Weather condition %r has no matching icon; showing the unknown icon.", condition)
    return _apply_daylight(icon, is_day)


def icon_for_family(family: str, *, is_day: bool = True) -> str:
    """Turn a provider's already-classified icon family into a shared icon key.

    Use this when the provider reports a precise code (such as Open-Meteo's WMO codes)
    so the icon never depends on guessing from display text.
    """
    if family not in ICON_KEYS:
        return "unknown"
    return _apply_daylight(family, is_day)


def parse_datetime(value: str, tz: ZoneInfo) -> datetime:
    """Parse provider ISO time and attach local timezone to naive values."""
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=tz)
    return parsed.astimezone(tz)


def parse_local_date(value: str) -> date:
    """Parse provider local-date values."""
    return date.fromisoformat(value)


def probability(value: Any) -> int | None:
    """Convert provider precipitation values to a bounded whole percentage."""
    if value is None:
        return None
    number = value.get("value") if isinstance(value, dict) else value
    if number is None:
        return None
    return max(0, min(100, round(float(number))))


def normalize_current(
    *,
    temp: float,
    feels_like: float | None,
    condition: str,
    precip_chance: int | None,
    is_day: bool,
    icon_family: str | None = None,
) -> CurrentWeather:
    """Build the shared current-conditions model.

    ``icon_family`` is used directly when the provider knows the exact condition;
    otherwise the icon is derived from the ``condition`` wording.
    """
    icon_key = (
        icon_for_family(icon_family, is_day=is_day)
        if icon_family is not None
        else icon_for_condition(condition, is_day=is_day)
    )
    return CurrentWeather(
        temp=temp,
        feels_like=feels_like,
        condition=condition,
        icon_key=icon_key,
        precip_chance=precip_chance,
    )


def today_summary(
    daily: list[DailyForecast],
    *,
    today: date,
    hourly: list[HourlyForecast],
) -> TodayWeather:
    """Derive today's high/low and precipitation from normalized forecast points."""
    today_forecast = next((item for item in daily if item.date == today), None)
    today_hours = [
        item
        for item in hourly
        if item.time.date() == today
    ]
    chances = [item.precip_chance for item in today_hours if item.precip_chance is not None]
    if today_forecast is not None:
        high, low = today_forecast.hi, today_forecast.lo
        chance = today_forecast.precip_chance
        icon_key = today_forecast.icon_key
    else:
        temperatures = [item.temp for item in today_hours]
        high = max(temperatures) if temperatures else None
        low = min(temperatures) if temperatures else None
        chance = max(chances) if chances else None
        icon_key = today_hours[0].icon_key if today_hours else "unknown"
    if chance is None and chances:
        chance = max(chances)
    return TodayWeather(hi=high, lo=low, precip_chance=chance, icon_key=icon_key)


def day_period_is_day(value: datetime, tz: ZoneInfo) -> bool:
    """Approximate day/night selection when providers do not supply an icon variant."""
    local = value.astimezone(tz)
    return time(6) <= local.timetz().replace(tzinfo=None) < time(18)


def alert_from_nws(feature: dict[str, Any]) -> WeatherAlert | None:
    """Extract a compact NWS alert, ignoring malformed alert entries."""
    properties = feature.get("properties", {})
    headline = properties.get("headline") or properties.get("event")
    severity = properties.get("severity")
    if not headline or not severity:
        return None
    return WeatherAlert(headline=str(headline), severity=str(severity))


def whole_degrees(value: float | None) -> float | None:
    """Round a temperature half-up to a whole degree (55.5 -> 56, -0.4 -> 0)."""
    if value is None:
        return None
    return float(math.floor(value + 0.5)) + 0.0


def round_snapshot(snapshot: WeatherSnapshot) -> WeatherSnapshot:
    """Return a snapshot with every displayed temperature rounded to whole degrees."""
    current = snapshot.current.model_copy(
        update={
            "temp": whole_degrees(snapshot.current.temp),
            "feels_like": whole_degrees(snapshot.current.feels_like),
        }
    )
    today = snapshot.today.model_copy(
        update={"hi": whole_degrees(snapshot.today.hi), "lo": whole_degrees(snapshot.today.lo)}
    )
    hourly = [point.model_copy(update={"temp": whole_degrees(point.temp)}) for point in snapshot.hourly]
    daily = [
        point.model_copy(update={"hi": whole_degrees(point.hi), "lo": whole_degrees(point.lo)})
        for point in snapshot.daily
    ]
    return snapshot.model_copy(
        update={"current": current, "today": today, "hourly": hourly, "daily": daily}
    )
