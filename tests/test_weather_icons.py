"""Weather icon selection: the right icon for snow, sleet, storms and every Open-Meteo code."""

from __future__ import annotations

import logging
from typing import get_args

import pytest
from test_weather import NOW, PROJECT_ROOT, _config, _fixture, _openmeteo_session

from dashboard.models import WeatherIconKey
from dashboard.sources import OpenMeteoWeatherProvider
from dashboard.sources.weather_common import ICON_KEYS, icon_for_condition, icon_for_family
from dashboard.sources.weather_openmeteo import _WMO_CONDITIONS, _condition

# --------------------------------------------------------------------- Open-Meteo (WMO) codes

WMO_EXPECTED = {
    0: "clear_day",
    1: "clear_day",
    2: "partly_cloudy_day",
    3: "cloudy",
    45: "fog",
    48: "fog",
    51: "rain",
    53: "rain",
    55: "rain",
    56: "sleet",
    57: "sleet",
    61: "rain",
    63: "rain",
    65: "rain",
    66: "sleet",
    67: "sleet",
    71: "snow",
    73: "snow",
    75: "snow",
    77: "snow",
    80: "rain",
    81: "rain",
    82: "rain",
    85: "snow",
    86: "snow",
    95: "thunderstorm",
    96: "thunderstorm",
    99: "thunderstorm",
}


def test_every_wmo_code_is_covered_by_this_test() -> None:
    assert set(WMO_EXPECTED) == set(_WMO_CONDITIONS)


@pytest.mark.parametrize("code, expected", sorted(WMO_EXPECTED.items()))
def test_wmo_code_maps_to_the_right_icon(code: int, expected: str) -> None:
    _, family = _condition(code)
    assert icon_for_family(family, is_day=True) == expected


@pytest.mark.parametrize("code", [None, "", "abc", 4, 100, -1])
def test_unknown_wmo_codes_get_the_unknown_icon(code: object) -> None:
    _, family = _condition(code)
    assert icon_for_family(family) == "unknown"


def test_snow_showers_regression_current_hourly_and_daily() -> None:
    """Snow showers (WMO 85/86) used to show the rain icon because of the word "showers"."""
    payload = _fixture("openmeteo.json")
    assert isinstance(payload, dict)
    payload["current"]["weather_code"] = 85
    payload["current"]["is_day"] = 1
    payload["hourly"]["weather_code"] = [86] * len(payload["hourly"]["weather_code"])
    payload["daily"]["weather_code"] = [85] * len(payload["daily"]["weather_code"])
    provider = OpenMeteoWeatherProvider(
        _config(provider="openmeteo", fallback_provider=None),
        timezone_name="America/Chicago",
        session=_openmeteo_session(payload),
    )

    snapshot = provider.fetch_snapshot(now=NOW)

    assert snapshot.current.condition == "Snow showers"
    assert snapshot.current.icon_key == "snow"
    assert snapshot.today.icon_key == "snow"
    assert {point.icon_key for point in snapshot.hourly} == {"snow"}
    assert {point.icon_key for point in snapshot.daily} == {"snow"}


def test_freezing_rain_shows_the_wintry_mix_icon_not_plain_rain() -> None:
    payload = _fixture("openmeteo.json")
    assert isinstance(payload, dict)
    payload["current"]["weather_code"] = 66
    provider = OpenMeteoWeatherProvider(
        _config(provider="openmeteo", fallback_provider=None),
        timezone_name="America/Chicago",
        session=_openmeteo_session(payload),
    )
    assert provider.fetch_snapshot(now=NOW).current.icon_key == "sleet"


@pytest.mark.parametrize(
    "is_day, clear, partly",
    [(True, "clear_day", "partly_cloudy_day"), (False, "clear_night", "partly_cloudy_night")],
)
def test_day_and_night_variants(is_day: bool, clear: str, partly: str) -> None:
    assert icon_for_family("clear", is_day=is_day) == clear
    assert icon_for_family("partly_cloudy", is_day=is_day) == partly
    for steady in ("snow", "sleet", "rain", "cloudy", "thunderstorm", "fog"):
        assert icon_for_family(steady, is_day=is_day) == steady


# --------------------------------------------------------------------- text wording (NWS and others)

WORDING = {
    "Light Snow": "snow",
    "Snow": "snow",
    "Heavy Snow": "snow",
    "Snow Showers": "snow",
    "Light Snow Showers": "snow",
    "Chance Snow Showers": "snow",
    "Snow Likely": "snow",
    "Slight Chance Light Snow": "snow",
    "Snow And Fog": "snow",
    "Blizzard": "snow",
    "Blowing Snow": "snow",
    "Flurries": "snow",
    "Rain And Snow": "sleet",
    "Rain/Snow": "sleet",
    "Light Rain/Snow": "sleet",
    "Chance Rain Showers then Chance Snow Showers": "sleet",
    "Freezing Rain": "sleet",
    "Freezing Drizzle": "sleet",
    "Wintry Mix": "sleet",
    "Ice Pellets": "sleet",
    "Sleet": "sleet",
    "Hail": "sleet",
    "Rain": "rain",
    "Rain Showers": "rain",
    "Light Drizzle": "rain",
    "Showers in the Vicinity": "rain",
    "Rain Fog/Mist": "rain",
    "Chance Showers": "rain",
    "Thunderstorm": "thunderstorm",
    "Showers And Thunderstorms": "thunderstorm",
    "Thunderstorm With Hail": "thunderstorm",
    "Chance T-storms": "thunderstorm",
    "Fog": "fog",
    "Fog/Mist": "fog",
    "Patchy Fog": "fog",
    "Freezing Fog": "fog",
    "Haze": "fog",
    "Smoke": "fog",
    "Overcast": "cloudy",
    "Mostly Cloudy": "cloudy",
    "Cloudy": "cloudy",
    "Partly Cloudy": "partly_cloudy_day",
    "Partly Sunny": "partly_cloudy_day",
    "A Few Clouds": "partly_cloudy_day",
    "Clear": "clear_day",
    "Sunny": "clear_day",
    "Mostly Sunny": "clear_day",
    "Mostly Clear": "clear_day",
    "Fair": "clear_day",
    "Fair/Windy": "clear_day",
    "Windy": "windy",
    "Breezy": "windy",
}


@pytest.mark.parametrize("text, expected", sorted(WORDING.items()))
def test_wording_maps_to_the_right_icon(text: str, expected: str) -> None:
    assert icon_for_condition(text) == expected


def test_wording_is_case_insensitive_and_night_aware() -> None:
    assert icon_for_condition("  LIGHT SNOW SHOWERS ") == "snow"
    assert icon_for_condition("Partly Sunny", is_day=False) == "partly_cloudy_night"
    assert icon_for_condition("Mostly Clear", is_day=False) == "clear_night"
    assert icon_for_condition("Snow Showers", is_day=False) == "snow"


def test_unrecognised_wording_is_logged_once(caplog: pytest.LogCaptureFixture) -> None:
    with caplog.at_level(logging.WARNING):
        assert icon_for_condition("Volcanic Eruption") == "unknown"
        assert icon_for_condition("Volcanic Eruption") == "unknown"
        assert icon_for_condition("Unknown") == "unknown"
    assert (
        caplog.text.count("Volcanic Eruption") == 1 or caplog.text.count("volcanic eruption") == 1
    )
    assert "Unknown'" not in caplog.text


@pytest.mark.parametrize(
    "key",
    [
        "clear_day",
        "partly_cloudy_day",
        "cloudy",
        "fog",
        "rain",
        "snow",
        "sleet",
        "thunderstorm",
        "windy",
        "unknown",
    ],
)
def test_icon_key_survives_the_nws_current_from_hourly_round_trip(key: str) -> None:
    """NWS falls back to ``icon_key.replace('_', ' ').title()`` as the condition; it must map back."""
    assert icon_for_condition(key.replace("_", " ").title()) == key


# --------------------------------------------------------------------- contract and assets


def test_every_icon_key_is_in_the_data_contract_and_has_an_svg() -> None:
    assert ICON_KEYS <= set(get_args(WeatherIconKey))
    for key in ICON_KEYS:
        assert (PROJECT_ROOT / "static" / "icons" / f"{key}.svg").is_file(), key
