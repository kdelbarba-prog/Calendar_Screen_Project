"""Read, validate and update the files behind the admin page.

Three files can change: ``config/config.yaml`` (calendars), ``config/colors.local.yaml``
(custom and edited colors) and ``.env`` (private feed URLs). Every update is
validated with the same pydantic models the dashboard itself uses, applied with the
comment-preserving patchers, and written atomically with a ``.bak`` copy first.

Feed URLs are write-only: they are accepted from the browser and stored in ``.env``
but never returned by any method here.
"""

from __future__ import annotations

import copy
import hashlib
import os
import re
import stat
import threading
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import yaml
from dotenv import dotenv_values
from pydantic import SecretStr, ValidationError

from dashboard.admin.envfile import VARIABLE_NAME, EnvValueError, env_keys, patch_env
from dashboard.admin.settings import (
    FIELDS,
    SECTIONS,
    SettingsError,
    apply_settings,
    current_values,
)
from dashboard.admin.yaml_patch import YamlPatchError, patch_yaml
from dashboard.config import (
    CONFIG_DIRECTORY,
    LOCAL_PALETTE_FILENAME,
    PALETTE_FILENAME,
    PROJECT_ROOT,
    AdminConfig,
    CalendarConfig,
    DashboardConfig,
    PaletteColor,
    _format_validation_error,
)

COLOR_KEYS = ("bg", "fg", "tentative_bg", "tentative_fg")
COLOR_NAME = re.compile(r"[a-z][a-z0-9_-]{0,31}")
MAX_CALENDARS = 50
MAX_URL_LENGTH = 2048
DEFAULT_REFRESH_MINUTES = 5
LOCAL_PALETTE_HEADER = (
    "# Custom and edited calendar colors. Managed by the admin page; safe to edit by hand.\n"
    "# Entries here add colors or replace a shipped color of the same name (see colors.yaml).\n"
    "\n"
)
LOOPBACK_HOSTS = {"localhost", "127.0.0.1", "::1"}


class StoreError(Exception):
    """A problem with a requested change; the message is safe to show to the user."""


class RevisionConflict(StoreError):
    """The files changed on disk after the browser loaded them."""


@dataclass(frozen=True)
class AdminPaths:
    """Locations of the files the admin page reads and writes."""

    config: Path
    example: Path
    palette: Path
    local_palette: Path
    env: Path

    @classmethod
    def for_project(cls, root: Path | str = PROJECT_ROOT) -> AdminPaths:
        """Return the standard layout under a project root."""
        config_directory = Path(root) / CONFIG_DIRECTORY.name
        return cls(
            config=config_directory / "config.yaml",
            example=config_directory / "config.example.yaml",
            palette=config_directory / PALETTE_FILENAME,
            local_palette=config_directory / LOCAL_PALETTE_FILENAME,
            env=Path(root) / ".env",
        )


@dataclass(frozen=True)
class _Snapshot:
    config_text: str
    config_exists: bool
    palette_text: str
    local_text: str
    env_text: str

    @property
    def revision(self) -> str:
        digest = hashlib.sha256()
        for part in (
            self.config_text if self.config_exists else "",
            self.local_text,
            self.env_text,
        ):
            digest.update(hashlib.sha256(part.encode("utf-8")).digest())
        return digest.hexdigest()[:24]


# --------------------------------------------------------------------------- file helpers


def _read_text(path: Path) -> str:
    """Read a file as UTF-8 without translating line endings; missing files read as empty."""
    try:
        return path.read_bytes().decode("utf-8")
    except FileNotFoundError:
        return ""
    except (OSError, UnicodeDecodeError) as exc:
        raise StoreError(f"Could not read {path.name}.") from exc


def _write_private(path: Path, data: bytes, mode: int) -> None:
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    with os.fdopen(descriptor, "wb") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())
    os.chmod(path, mode)


def _write_atomic(path: Path, text: str, *, default_mode: int) -> None:
    """Back up the current file, then replace it atomically, keeping its permissions."""
    path.parent.mkdir(parents=True, exist_ok=True)
    mode = stat.S_IMODE(path.stat().st_mode) if path.exists() else default_mode
    if path.exists():
        _write_private(path.with_name(path.name + ".bak"), path.read_bytes(), mode)
    temporary = path.with_name(f".{path.name}.tmp")
    try:
        _write_private(temporary, text.encode("utf-8"), mode)
        os.replace(temporary, path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise


def validate_feed_url(value: str) -> str:
    """Check a calendar feed URL without ever echoing it back in an error."""
    url = value.strip()
    if not url or len(url) > MAX_URL_LENGTH or re.search(r"\s", url) or "\x00" in url:
        raise StoreError("The feed URL must be a single line of at most 2048 characters.")
    try:
        parts = urlsplit(url)
        hostname = (parts.hostname or "").lower()
    except ValueError as exc:
        raise StoreError("The feed URL is not valid.") from exc
    if not hostname:
        raise StoreError("The feed URL is not valid.")
    if parts.scheme in {"https", "webcal"}:
        return url
    if parts.scheme == "http" and hostname in LOOPBACK_HOSTS:
        return url
    raise StoreError("The feed URL must start with https:// or webcal://.")


def _timezone_names() -> list[str]:
    """Return the known IANA zone names for the form's suggestions (empty if unavailable)."""
    try:
        from zoneinfo import available_timezones

        return sorted(name for name in available_timezones() if "/" in name and not name.startswith(("posix", "right", "Etc")))
    except Exception:  # noqa: BLE001 - suggestions are optional
        return []


# --------------------------------------------------------------------------- store


class ConfigStore:
    """Thread-safe access to the editable configuration files."""

    def __init__(self, paths: AdminPaths) -> None:
        self.paths = paths
        self._lock = threading.Lock()

    # ----- reading

    def _snapshot(self) -> _Snapshot:
        config_exists = self.paths.config.exists()
        config_text = _read_text(self.paths.config if config_exists else self.paths.example)
        return _Snapshot(
            config_text=config_text,
            config_exists=config_exists,
            palette_text=_read_text(self.paths.palette),
            local_text=_read_text(self.paths.local_palette),
            env_text=_read_text(self.paths.env),
        )

    @staticmethod
    def _parse_mapping(text: str, label: str) -> dict[str, Any]:
        try:
            data = yaml.safe_load(text)
        except yaml.YAMLError as exc:
            raise StoreError(f"{label} is not valid YAML; fix it by hand first.") from exc
        if data is None:
            return {}
        if not isinstance(data, dict):
            raise StoreError(f"{label} must be a mapping of settings.")
        return data

    @staticmethod
    def _normalize_color(name: str, values: Any) -> dict[str, str]:
        if not isinstance(values, Mapping) or set(values) != set(COLOR_KEYS):
            raise StoreError(f"Color '{name}' needs exactly these fields: {', '.join(COLOR_KEYS)}.")
        try:
            color = PaletteColor.model_validate(dict(values))
        except ValidationError as exc:
            raise StoreError(f"Color '{name}': {_format_validation_error(exc)}") from exc
        return {key: getattr(color, key) for key in COLOR_KEYS}

    def _palettes(self, snapshot: _Snapshot) -> tuple[dict[str, dict[str, str]], dict[str, Any]]:
        """Return the shipped palette (normalized) and the raw local overrides."""
        shipped_raw = self._parse_mapping(snapshot.palette_text, PALETTE_FILENAME)
        shipped = {str(n): self._normalize_color(str(n), v) for n, v in shipped_raw.items()}
        local_raw = self._parse_mapping(snapshot.local_text, LOCAL_PALETTE_FILENAME)
        for name, values in local_raw.items():
            self._normalize_color(str(name), values)
        return shipped, local_raw

    def admin_settings(self) -> AdminConfig:
        """Return the ``admin:`` settings, falling back to defaults if the file is unusable."""
        try:
            raw = self._parse_mapping(self._snapshot().config_text, "config.yaml")
            return AdminConfig.model_validate(raw.get("admin") or {})
        except (StoreError, ValidationError):
            return AdminConfig()

    def state(self) -> dict[str, Any]:
        """Return everything the browser needs, without any feed URL."""
        snapshot = self._snapshot()
        shipped, local_raw = self._palettes(snapshot)
        effective = dict(shipped)
        effective.update({str(n): self._normalize_color(str(n), v) for n, v in local_raw.items()})
        result: dict[str, Any] = {
            "revision": snapshot.revision,
            "config_file": "config.yaml" if snapshot.config_exists else "config.example.yaml",
            "config_file_exists": snapshot.config_exists,
            "palette": effective,
            "shipped_palette": shipped,
            "calendars": [],
            "settings": {},
            "settings_fields": [field.describe() for field in FIELDS],
            "settings_sections": [list(section) for section in SECTIONS],
            "timezones": _timezone_names(),
            "error": None,
        }
        raw = self._parse_mapping(snapshot.config_text, "config.yaml")
        try:
            config = DashboardConfig.model_validate(raw)
        except ValidationError as exc:
            result["error"] = f"config.yaml has a problem: {_format_validation_error(exc)}"
            return result
        configured = env_keys(snapshot.env_text) | {k for k, v in os.environ.items() if v}
        result["timezone"] = config.display.timezone
        result["settings"] = current_values(config)
        result["calendars"] = [
            {
                "index": index,
                "name": calendar.name,
                "type": calendar.type,
                "color": calendar.color,
                "enabled": calendar.enabled,
                "refresh_minutes": calendar.refresh_minutes,
                "emoji": calendar.emoji,
                "my_email": calendar.my_email,
                "show_declined": calendar.show_declined,
                "show_tentative": calendar.show_tentative,
                "exclude": list(calendar.exclude),
                "url_env_var": calendar.url_env_var,
                "url_set": bool(calendar.url_env_var and calendar.url_env_var in configured),
            }
            for index, calendar in enumerate(config.calendars)
        ]
        return result

    # ----- background photos

    def backgrounds(self):
        """Return a photo library for the configured background folder."""
        from datetime import UTC, datetime
        from zoneinfo import ZoneInfo

        from dashboard.admin.backgrounds import BackgroundLibrary

        config = self._validated_config(self._snapshot())
        try:
            today = datetime.now(ZoneInfo(config.display.timezone)).date()
        except Exception:  # noqa: BLE001 - missing tz data must not break photo management
            today = datetime.now(UTC).date()
        return BackgroundLibrary(
            self.paths.env.parent,
            config.backgrounds.folder,
            month_folders=config.backgrounds.month_folders,
            today=today,
        )

    # ----- feed testing

    def feed_test_inputs(
        self, index: int | None, url: str | None
    ) -> tuple[CalendarConfig, str, str, str]:
        """Build what a feed test needs: calendar settings, timezone, user agent, location mode."""
        snapshot = self._snapshot()
        config = self._validated_config(snapshot)
        feed_url = url.strip() if isinstance(url, str) and url.strip() else None
        name, variable = "Feed test", "FEED_TEST_URL"
        if feed_url is None:
            if not isinstance(index, int) or not 0 <= index < len(config.calendars):
                raise StoreError("Enter a feed URL to test.")
            saved = config.calendars[index]
            if saved.type != "ics" or not saved.url_env_var:
                raise StoreError("Only ICS feeds can be tested.")
            name, variable = saved.name, saved.url_env_var
            feed_url = dotenv_values(self.paths.env).get(variable) or os.environ.get(variable)
            if not feed_url:
                raise StoreError("No feed URL is saved for this calendar yet.")
        feed_url = validate_feed_url(feed_url)
        calendar = CalendarConfig(
            name=name,
            type="ics",
            url_env_var=variable,
            color="test",
            url=SecretStr(feed_url),
        )
        return (
            calendar,
            config.display.timezone,
            config.weather.user_agent,
            config.calendar_view.location_mode,
        )

    def _validated_config(self, snapshot: _Snapshot) -> DashboardConfig:
        raw = self._parse_mapping(snapshot.config_text, "config.yaml")
        try:
            return DashboardConfig.model_validate(raw)
        except ValidationError as exc:
            raise StoreError(f"config.yaml has a problem: {_format_validation_error(exc)}") from exc

    # ----- updating

    def apply(self, update: Mapping[str, Any]) -> dict[str, Any]:
        """Validate and save a change to the palette and/or calendars; return the new state."""
        with self._lock:
            snapshot = self._snapshot()
            if update.get("revision") != snapshot.revision:
                raise RevisionConflict(
                    "The files changed on disk since this page loaded. Reload the page, then redo your edits."
                )
            shipped, local_raw = self._palettes(snapshot)
            new_local_raw = self._updated_palette(update.get("palette"), shipped, local_raw)
            effective = dict(shipped)
            effective.update({str(n): self._normalize_color(str(n), v) for n, v in new_local_raw.items()})

            config_raw = self._parse_mapping(snapshot.config_text, "config.yaml")
            config = self._validated_config(snapshot)
            new_config_raw, origins, env_changes = config_raw, None, {}
            if update.get("calendars") is not None:
                new_config_raw, origins, env_changes = self._updated_calendars(
                    update["calendars"], config_raw, config, snapshot.env_text
                )
            if update.get("settings") is not None:
                try:
                    new_config_raw = apply_settings(
                        new_config_raw, update["settings"], current_values(config)
                    )
                except SettingsError as exc:
                    raise StoreError(str(exc)) from exc
            new_config = self._validate_new_config(new_config_raw, effective)

            new_env_text = self._patched_env(snapshot.env_text, env_changes)
            self._check_feed_urls(new_config, new_env_text)

            try:
                new_config_text = (
                    patch_yaml(snapshot.config_text, new_config_raw, origins=origins)
                    if new_config_raw != config_raw
                    else snapshot.config_text
                )
                new_local_text = snapshot.local_text
                if new_local_raw != local_raw:
                    base = snapshot.local_text if snapshot.local_text.strip() else LOCAL_PALETTE_HEADER
                    new_local_text = patch_yaml(base, new_local_raw)
            except YamlPatchError as exc:
                raise StoreError(
                    "Your file's layout could not be edited safely, so nothing was saved. "
                    "Edit it by hand instead."
                ) from exc

            # Write the secrets first and config.yaml last: the running dashboard waits for the
            # files to settle, then reloads using whatever is on disk.
            if new_env_text != snapshot.env_text:
                _write_atomic(self.paths.env, new_env_text, default_mode=0o600)
            if new_local_text != snapshot.local_text:
                _write_atomic(self.paths.local_palette, new_local_text, default_mode=0o644)
            if new_config_text != snapshot.config_text:
                _write_atomic(self.paths.config, new_config_text, default_mode=0o640)
        return self.state()

    def _updated_palette(
        self,
        palette: Any,
        shipped: Mapping[str, Mapping[str, str]],
        local_raw: Mapping[str, Any],
    ) -> dict[str, Any]:
        if palette is None:
            return dict(local_raw)
        if not isinstance(palette, Mapping) or not palette:
            raise StoreError("The color palette must be a non-empty set of named colors.")
        missing = sorted(set(shipped) - set(palette))
        if missing:
            raise StoreError(f"Shipped colors cannot be deleted: {', '.join(missing)}.")
        new_local: dict[str, Any] = {}
        for name, values in palette.items():
            if not isinstance(name, str) or not COLOR_NAME.fullmatch(name):
                raise StoreError(
                    "Color names must start with a lowercase letter and use only lowercase "
                    "letters, digits, '-' or '_' (32 characters at most)."
                )
            color = self._normalize_color(name, values)
            if name in shipped and color == shipped[name]:
                continue
            existing = local_raw.get(name)
            if existing is not None and self._normalize_color(name, existing) == color:
                new_local[name] = existing
            else:
                new_local[name] = color
        return new_local

    def _updated_calendars(
        self,
        items: Any,
        config_raw: Mapping[str, Any],
        config: DashboardConfig,
        env_text: str,
    ) -> tuple[dict[str, Any], dict[tuple[str | int, ...], list[int | None]], dict[str, str | None]]:
        if not isinstance(items, Sequence) or isinstance(items, (str, bytes)):
            raise StoreError("Calendars must be a list.")
        if len(items) > MAX_CALENDARS:
            raise StoreError(f"At most {MAX_CALENDARS} calendars are supported.")
        old_raw = list(config_raw.get("calendars") or [])
        taken_variables = {c.url_env_var for c in config.calendars if c.url_env_var} | env_keys(env_text)
        new_raw: list[dict[str, Any]] = []
        origins: list[int | None] = []
        env_changes: dict[str, str | None] = {}
        seen_indexes: set[int] = set()

        for item in items:
            if not isinstance(item, Mapping):
                raise StoreError("Each calendar must be an object.")
            index = item.get("index")
            if index is None:
                raw_item = self._new_calendar(item, taken_variables)
            else:
                if not isinstance(index, int) or isinstance(index, bool) or not 0 <= index < len(old_raw):
                    raise StoreError("A calendar refers to an entry that no longer exists. Reload the page.")
                if index in seen_indexes:
                    raise StoreError("A calendar was listed twice.")
                seen_indexes.add(index)
                raw_item = self._edited_calendar(item, copy.deepcopy(old_raw[index]), config.calendars[index])
            origins.append(index)
            new_raw.append(raw_item)
            url = item.get("url")
            if isinstance(url, str) and url.strip():
                if raw_item.get("type", "ics") != "ics":
                    raise StoreError("Only ICS calendars have a feed URL.")
                env_changes[raw_item["url_env_var"]] = validate_feed_url(url)

        names = [str(raw_item["name"]).casefold() for raw_item in new_raw]
        if len(set(names)) != len(names):
            raise StoreError("Calendar names must be unique.")
        used = {raw_item.get("url_env_var") for raw_item in new_raw}
        for index, calendar in enumerate(config.calendars):
            if index not in seen_indexes and calendar.url_env_var and calendar.url_env_var not in used:
                env_changes.setdefault(calendar.url_env_var, None)
        new_config_raw = dict(config_raw)
        new_config_raw["calendars"] = new_raw
        return new_config_raw, {("calendars",): origins}, env_changes

    @staticmethod
    def _expect(item: Mapping[str, Any], field: str, kind: type, label: str) -> Any:
        value = item[field]
        if not isinstance(value, kind) or (kind is int and isinstance(value, bool)):
            raise StoreError(f"{label} has an invalid value for '{field}'.")
        return value

    def _edited_calendar(
        self, item: Mapping[str, Any], raw: dict[str, Any], current: CalendarConfig
    ) -> dict[str, Any]:
        label = f"Calendar '{current.name}'"
        if item.get("type", current.type) != current.type:
            raise StoreError(f"{label}: the calendar type cannot be changed.")
        simple: dict[str, type] = {
            "name": str,
            "color": str,
            "enabled": bool,
            "refresh_minutes": int,
            "show_declined": bool,
            "show_tentative": bool,
        }
        for field, kind in simple.items():
            if field in item and item[field] is not None:
                value = self._expect(item, field, kind, label)
                if value != getattr(current, field) or type(value) is not type(getattr(current, field)):
                    raw[field] = value.strip() if isinstance(value, str) else value
        for field in ("emoji", "my_email"):
            if field in item:
                value = item[field]
                if value is not None and not isinstance(value, str):
                    raise StoreError(f"{label} has an invalid value for '{field}'.")
                value = (value or "").strip() or None
                if value != getattr(current, field):
                    raw[field] = value
        if "exclude" in item:
            value = item["exclude"]
            if not isinstance(value, list) or not all(isinstance(entry, str) for entry in value):
                raise StoreError(f"{label} has an invalid value for 'exclude'.")
            value = [entry.strip() for entry in value if entry.strip()]
            if value != current.exclude:
                raw["exclude"] = value
        return raw

    def _new_calendar(self, item: Mapping[str, Any], taken_variables: set[str]) -> dict[str, Any]:
        name = item.get("name")
        if not isinstance(name, str) or not name.strip():
            raise StoreError("Every calendar needs a name.")
        name = name.strip()
        label = f"Calendar '{name}'"
        kind = item.get("type", "ics")
        if kind not in {"ics", "us_holidays"}:
            raise StoreError(f"{label}: unknown calendar type.")
        color = item.get("color")
        if not isinstance(color, str) or not color:
            raise StoreError(f"{label} needs a color.")
        enabled = item.get("enabled", True)
        if not isinstance(enabled, bool):
            raise StoreError(f"{label} has an invalid value for 'enabled'.")
        emoji = item.get("emoji")
        if emoji is not None and not isinstance(emoji, str):
            raise StoreError(f"{label} has an invalid value for 'emoji'.")
        emoji = (emoji or "").strip() or None
        if kind == "us_holidays":
            exclude = item.get("exclude") or []
            if not isinstance(exclude, list) or not all(isinstance(entry, str) for entry in exclude):
                raise StoreError(f"{label} has an invalid value for 'exclude'.")
            return {
                "name": name,
                "type": "us_holidays",
                "color": color,
                "emoji": emoji,
                "enabled": enabled,
                "exclude": [entry.strip() for entry in exclude if entry.strip()],
            }
        variable = self._new_variable(name, taken_variables)
        taken_variables.add(variable)
        raw: dict[str, Any] = {
            "name": name,
            "type": "ics",
            "url_env_var": variable,
            "color": color,
            "enabled": enabled,
            "emoji": emoji,
            "my_email": (item.get("my_email") or "").strip() or None,
            "show_declined": self._flag(item, "show_declined", False, label),
            "show_tentative": self._flag(item, "show_tentative", True, label),
        }
        refresh = item.get("refresh_minutes", DEFAULT_REFRESH_MINUTES)
        if not isinstance(refresh, int) or isinstance(refresh, bool):
            raise StoreError(f"{label} has an invalid value for 'refresh_minutes'.")
        if refresh != DEFAULT_REFRESH_MINUTES:
            raw["refresh_minutes"] = refresh
        return raw

    @staticmethod
    def _flag(item: Mapping[str, Any], field: str, default: bool, label: str) -> bool:
        value = item.get(field, default)
        if not isinstance(value, bool):
            raise StoreError(f"{label} has an invalid value for '{field}'.")
        return value

    @staticmethod
    def _new_variable(name: str, taken: set[str]) -> str:
        slug = re.sub(r"[^A-Z0-9]+", "_", name.upper()).strip("_")[:40] or "CALENDAR"
        if not slug[0].isalpha():
            slug = f"CAL_{slug}"
        candidate, counter = f"{slug}_CALENDAR_URL", 2
        while candidate in taken:
            candidate = f"{slug}_{counter}_CALENDAR_URL"
            counter += 1
        if not VARIABLE_NAME.fullmatch(candidate):
            raise StoreError("Could not create a safe variable name for this calendar's feed URL.")
        return candidate

    @staticmethod
    def _validate_new_config(raw: Mapping[str, Any], palette: Mapping[str, Any]) -> DashboardConfig:
        try:
            config = DashboardConfig.model_validate(dict(raw))
        except ValidationError as exc:
            raise StoreError(_format_validation_error(exc)) from exc
        identifiers = [calendar.source_id for calendar in config.calendars]
        if len(set(identifiers)) != len(identifiers):
            raise StoreError("Two calendars would share the same feed variable or name.")
        for calendar in config.calendars:
            if calendar.color not in palette:
                raise StoreError(f"Calendar '{calendar.name}' uses a color that does not exist: {calendar.color}.")
        return config

    @staticmethod
    def _patched_env(env_text: str, changes: Mapping[str, str | None]) -> str:
        if not changes:
            return env_text
        try:
            return patch_env(env_text, changes)
        except EnvValueError as exc:
            raise StoreError(f"A feed URL cannot be stored: {exc}.") from exc

    @staticmethod
    def _check_feed_urls(config: DashboardConfig, env_text: str) -> None:
        available = env_keys(env_text) | {k for k, v in os.environ.items() if v}
        for calendar in config.calendars:
            if calendar.enabled and calendar.url_env_var and calendar.url_env_var not in available:
                raise StoreError(
                    f"Calendar '{calendar.name}' is enabled but has no feed URL. "
                    "Paste its URL, or turn the calendar off."
                )
