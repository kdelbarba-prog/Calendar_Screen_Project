"""The display, calendar-view, weather and background settings the admin page can edit.

Only the fields listed in ``FIELDS`` can be changed from the browser. The ``server:``
and ``admin:`` sections are deliberately absent: changing the port or bind address from
the page that is served on it could lock the owner out or widen exposure, so those stay
hand-edited. Values are checked here for shape and range, then again by the same
pydantic models the dashboard loads with.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Any

from dashboard.config import DashboardConfig

MAX_TEXT_LENGTH = 200
TIME_PATTERN = re.compile(r"(?:[01]\d|2[0-3]):[0-5]\d")
FOLDER_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9 ._/-]{0,119}")
TIMEZONE_PATTERN = re.compile(r"[A-Za-z0-9_+/-]{1,64}")


class SettingsError(ValueError):
    """A rejected setting; the message is safe to show to the user."""


@dataclass(frozen=True)
class Field:
    """One editable setting, described once for the server checks and the browser form."""

    path: str
    section: str
    label: str
    kind: str  # bool | int | float | text | choice | time
    help: str = ""
    minimum: float | None = None
    maximum: float | None = None
    choices: tuple[str | None, ...] = ()
    nullable: bool = False

    def describe(self) -> dict[str, Any]:
        """Return the browser-facing description (no values)."""
        return {
            "path": self.path,
            "section": self.section,
            "label": self.label,
            "kind": self.kind,
            "help": self.help,
            "min": self.minimum,
            "max": self.maximum,
            "choices": list(self.choices),
            "nullable": self.nullable,
        }


SECTIONS: tuple[tuple[str, str], ...] = (
    ("display", "Clock and time zone"),
    ("calendar_view", "Calendar layout"),
    ("weather", "Weather"),
    ("backgrounds", "Background images"),
)

FIELDS: tuple[Field, ...] = (
    Field("display.timezone", "display", "Time zone", "text", "An IANA name such as America/Chicago."),
    Field("display.time_format", "display", "Clock format", "choice", choices=("12h", "24h")),
    Field("display.clock_show_seconds", "display", "Show seconds on the clock", "bool"),
    Field("display.night_theme.enabled", "display", "Dim the screen at night", "bool"),
    Field("display.night_theme.start", "display", "Night starts", "time", "24-hour time, for example 21:00."),
    Field("display.night_theme.end", "display", "Night ends", "time", "24-hour time, for example 06:30."),
    Field("calendar_view.min_weeks", "calendar_view", "Fewest weeks shown", "int", minimum=1, maximum=6),
    Field("calendar_view.max_weeks", "calendar_view", "Most weeks shown", "int", minimum=1, maximum=6),
    Field("calendar_view.max_events_per_day", "calendar_view", "Events per day", "int", minimum=1, maximum=50),
    Field("calendar_view.max_bar_lanes", "calendar_view", "Multi-day bar rows", "int", minimum=1, maximum=20),
    Field("calendar_view.max_title_chars", "calendar_view", "Title length (characters)", "int", minimum=1, maximum=200),
    Field("calendar_view.max_lines_per_event", "calendar_view", "Lines per event", "int", minimum=1, maximum=10),
    Field(
        "calendar_view.location_mode", "calendar_view", "Event location", "choice",
        "Show the city only, the full address, or nothing.", choices=("city", "full", "none"),
    ),
    Field("weather.provider", "weather", "Weather provider", "choice", "NWS covers the United States only.", choices=("nws", "openmeteo")),
    Field(
        "weather.fallback_provider", "weather", "Fallback provider", "choice",
        "Used when the main provider fails. Leave empty for none.", choices=(None, "nws", "openmeteo"), nullable=True,
    ),
    Field("weather.nws_station", "weather", "NWS station", "text", "Optional station code such as KORD. Only used by NWS.", nullable=True),
    Field("weather.lat", "weather", "Latitude", "float", minimum=-90, maximum=90),
    Field("weather.lon", "weather", "Longitude", "float", minimum=-180, maximum=180),
    Field("weather.units", "weather", "Units", "choice", choices=("imperial", "metric")),
    Field("weather.refresh_minutes", "weather", "Refresh (minutes)", "int", minimum=1, maximum=1440),
    Field("weather.user_agent", "weather", "Contact (user agent)", "text", "Sent to weather services; include an email or URL so they can reach you."),
    Field("backgrounds.enabled", "backgrounds", "Rotate backgrounds", "bool"),
    Field("backgrounds.folder", "backgrounds", "Image folder", "text", "A folder inside the project, such as backgrounds."),
    Field("backgrounds.change_minutes", "backgrounds", "Change every (minutes)", "int", minimum=1, maximum=1440),
    Field("backgrounds.month_folders", "backgrounds", "Use month folders", "bool", "Also rotate images from a subfolder named for the current month."),
)

FIELDS_BY_PATH = {field.path: field for field in FIELDS}


def _get(data: Mapping[str, Any], path: str, default: Any = None) -> Any:
    current: Any = data
    for part in path.split("."):
        if not isinstance(current, Mapping) or part not in current:
            return default
        current = current[part]
    return current


def current_values(config: DashboardConfig) -> dict[str, Any]:
    """Return the effective value of every editable setting, defaults included."""
    dumped = config.model_dump(mode="json", exclude={"calendars"})
    return {field.path: _get(dumped, field.path) for field in FIELDS}


def _check_folder(value: str) -> str:
    path = PurePosixPath(value.replace("\\", "/"))
    if (
        not FOLDER_PATTERN.fullmatch(value)
        or path.is_absolute()
        or any(part in {"..", "."} for part in path.parts)
        or value.endswith((" ", "."))
    ):
        raise SettingsError("The image folder must be a plain folder name inside the project (no '..').")
    return value


def clean_value(field: Field, value: Any) -> Any:
    """Check one submitted value for its field and return it in canonical form."""
    label = field.label
    if value is None or (isinstance(value, str) and not value.strip() and field.kind != "bool"):
        if field.nullable:
            return None
        raise SettingsError(f"{label} cannot be empty.")
    if field.kind == "bool":
        if not isinstance(value, bool):
            raise SettingsError(f"{label} must be on or off.")
        return value
    if field.kind == "int":
        if not isinstance(value, int) or isinstance(value, bool):
            raise SettingsError(f"{label} must be a whole number.")
    elif field.kind == "float":
        if not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(value):
            raise SettingsError(f"{label} must be a number.")
        value = float(value)
    elif field.kind == "choice":
        if value not in field.choices:
            raise SettingsError(f"{label} has an unsupported choice.")
        return value
    elif not isinstance(value, str):
        raise SettingsError(f"{label} must be text.")
    else:
        value = value.strip()
        if len(value) > MAX_TEXT_LENGTH or any(ord(char) < 32 for char in value):
            raise SettingsError(f"{label} must be one line of at most {MAX_TEXT_LENGTH} characters.")
        if field.kind == "time" and not TIME_PATTERN.fullmatch(value):
            raise SettingsError(f"{label} must be a 24-hour time such as 21:00.")
        if field.path == "backgrounds.folder":
            return _check_folder(value)
        if field.path == "display.timezone" and not TIMEZONE_PATTERN.fullmatch(value):
            raise SettingsError(f"{label} must be an IANA name such as America/Chicago.")
        return value
    if field.minimum is not None and value < field.minimum or field.maximum is not None and value > field.maximum:
        raise SettingsError(f"{label} must be between {field.minimum:g} and {field.maximum:g}.")
    return value


def apply_settings(
    raw: Mapping[str, Any], submitted: Any, current: Mapping[str, Any]
) -> dict[str, Any]:
    """Return a copy of the raw config with the changed settings applied.

    ``submitted`` maps dotted paths to new values. Values equal to the current
    effective value are ignored so untouched lines are never rewritten.
    """
    if not isinstance(submitted, Mapping):
        raise SettingsError("Settings must be an object.")
    result: dict[str, Any] = {key: value for key, value in raw.items()}
    for path, value in submitted.items():
        field = FIELDS_BY_PATH.get(path) if isinstance(path, str) else None
        if field is None:
            raise SettingsError("Unknown setting.")
        cleaned = clean_value(field, value)
        if cleaned == current.get(path) and type(cleaned) is type(current.get(path)):
            continue
        if field.kind == "float" and cleaned == current.get(path):
            continue
        node = result
        *parents, leaf = path.split(".")
        for part in parents:
            child = node.get(part)
            child = dict(child) if isinstance(child, Mapping) else {}
            node[part] = child
            node = child
        node[leaf] = cleaned
    return result
