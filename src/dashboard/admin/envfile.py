"""Line-based edits for the ``.env`` file that holds private calendar feed URLs.

Comments, blank lines, ordering and unrelated variables are left untouched. Values
are never logged or returned to callers: ``env_keys`` reports names only.
"""

from __future__ import annotations

import re
from collections.abc import Mapping

_LINE = re.compile(
    r"^(?P<prefix>[ \t]*(?:export[ \t]+)?)(?P<key>[A-Za-z_][A-Za-z0-9_]*)(?P<eq>[ \t]*=[ \t]*)(?P<rest>.*?)(?P<nl>\r?\n)?$"
)
_PLAIN_VALUE = re.compile(r"[A-Za-z0-9_./:@%+=&?~,-]+")
VARIABLE_NAME = re.compile(r"[A-Z][A-Z0-9_]{0,63}")


class EnvValueError(ValueError):
    """Raised when a value cannot be stored safely in a dotenv file."""


def _split_value(rest: str) -> tuple[str, str]:
    """Split the text after ``=`` into ``(value_token, trailing_comment_part)``."""
    stripped = rest.lstrip()
    if stripped[:1] in {"'", '"'}:
        quote = stripped[0]
        index = 1
        while index < len(stripped):
            if stripped[index] == "\\" and quote == '"':
                index += 2
                continue
            if stripped[index] == quote:
                return stripped[: index + 1], stripped[index + 1 :]
            index += 1
        return stripped, ""
    match = re.search(r"[ \t]+#", stripped)
    if match:
        return stripped[: match.start()], stripped[match.start() :]
    return stripped.rstrip(), ""


def _format_value(value: str) -> str:
    if not value or "\n" in value or "\r" in value or "\x00" in value:
        raise EnvValueError("value must be a single non-empty line")
    if "${" in value:
        raise EnvValueError("value must not contain '${'")
    if "\\" in value:
        raise EnvValueError("value must not contain a backslash")
    if _PLAIN_VALUE.fullmatch(value):
        return value
    if "'" in value:
        raise EnvValueError("value must not contain a single quote")
    return f"'{value}'"


def env_keys(text: str) -> set[str]:
    """Return names of variables that have a non-empty value (never the values)."""
    names: set[str] = set()
    for line in text.splitlines():
        if line.lstrip().startswith("#"):
            continue
        match = _LINE.match(line)
        if match and _split_value(match.group("rest"))[0].strip("'\""):
            names.add(match.group("key"))
    return names


def patch_env(text: str, changes: Mapping[str, str | None]) -> str:
    """Set (string) or remove (``None``) variables, preserving everything else."""
    for name, value in changes.items():
        if not VARIABLE_NAME.fullmatch(name):
            raise EnvValueError(f"invalid variable name {name!r}")
        if value is not None:
            _format_value(value)
    newline = "\r\n" if "\r\n" in text else "\n"
    lines = re.findall(r"[^\n]*\n|[^\n]+", text)
    pending = dict(changes)
    for index in range(len(lines) - 1, -1, -1):
        match = _LINE.match(lines[index].rstrip("\n").rstrip("\r")) if not lines[index].lstrip().startswith("#") else None
        if not match or match.group("key") not in pending:
            continue
        name = match.group("key")
        value = pending.pop(name)
        if value is None:
            del lines[index]
            continue
        _, trailing = _split_value(match.group("rest"))
        ending = newline if lines[index].endswith("\n") else ""
        lines[index] = f"{match.group('prefix')}{name}{match.group('eq')}{_format_value(value)}{trailing}{ending}"
    additions = [(name, value) for name, value in pending.items() if value is not None]
    if additions:
        if lines and not lines[-1].endswith("\n"):
            lines[-1] += newline
        lines.extend(f"{name}={_format_value(value)}{newline}" for name, value in additions)
    return "".join(lines)
