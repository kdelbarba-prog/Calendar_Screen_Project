"""Comment-preserving edits for the YAML files that the admin page manages.

``patch_yaml(text, new_data)`` returns new file text that parses to ``new_data``
while leaving every comment, blank line, key order and unchanged value exactly as
the user wrote it. It works by asking PyYAML for the position of each value
(``yaml.compose``) and changing only the characters or whole lines that differ.

Safety net: the result is parsed again and must equal ``new_data``; otherwise
``YamlPatchError`` is raised and the caller writes nothing.

Supported shapes are the ones this project uses: a block mapping at the top,
block sequences of mappings (calendars), nested block mappings, scalars, and
short flow lists such as ``exclude: []``. Anchors and aliases are rejected.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from typing import Any

import yaml
from yaml.nodes import MappingNode, Node, ScalarNode, SequenceNode

Path = tuple[str | int, ...]
Operation = tuple[Any, ...]

MAX_STEPS = 2000
_PLAIN_SAFE = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_./ -]*")


class YamlPatchError(ValueError):
    """Raised when a file cannot be edited safely."""


# --------------------------------------------------------------------------- text helpers


def _split_lines(text: str) -> list[str]:
    """Split on ``\\n`` only (matching PyYAML's line counting), keeping line endings."""
    return re.findall(r"[^\n]*\n|[^\n]+", text)


def _newline(text: str) -> str:
    return "\r\n" if "\r\n" in text else "\n"


def _insert_after_line(text: str, line_index: int, new_lines: Sequence[str], newline: str) -> str:
    lines = _split_lines(text)
    if lines:
        line_index = min(line_index, len(lines) - 1)
        if not lines[line_index].endswith("\n"):
            lines[line_index] += newline
        lines[line_index + 1 : line_index + 1] = [line + newline for line in new_lines]
    else:
        lines = [line + newline for line in new_lines]
    return "".join(lines)


def _delete_lines(text: str, first: int, last: int) -> str:
    """Delete lines ``first..last`` plus any comment lines directly above them.

    A comment block that starts on the very first line of the file is treated as
    the file header and is kept.
    """
    lines = _split_lines(text)
    start = first
    while start > 0 and lines[start - 1].lstrip().startswith("#"):
        start -= 1
    if start == 0:
        start = first
    del lines[start : last + 1]
    return "".join(lines)


def _mark_empty(text: str, key_node: Node | None, token: str) -> str:
    """Write ``[]`` or ``{}`` after a key whose last child was just removed."""
    if key_node is None:
        raise YamlPatchError("cannot empty a collection without a key")
    position = text.index(":", key_node.end_mark.index) + 1
    return f"{text[:position]} {token}{text[position:]}"


# --------------------------------------------------------------------------- rendering


def _roundtrips(rendered: str, value: Any) -> bool:
    try:
        loaded = yaml.safe_load(rendered)
    except yaml.YAMLError:
        return False
    return type(loaded) is type(value) and loaded == value


def _render_scalar(value: Any, *, quoted: bool = False) -> str:
    """Return YAML text for a scalar, quoting only when plain style would not round-trip."""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        rendered = repr(value)
        if not _roundtrips(rendered, value):
            raise YamlPatchError(f"cannot write number {value!r}")
        return rendered
    if isinstance(value, str):
        if (
            not quoted
            and _PLAIN_SAFE.fullmatch(value)
            and not value.endswith(" ")
            and _roundtrips(value, value)
        ):
            return value
        return json.dumps(value, ensure_ascii=False)
    raise YamlPatchError(f"cannot write value of type {type(value).__name__}")


def _render_key(key: Any) -> str:
    if not isinstance(key, str):
        raise YamlPatchError("only text keys are supported")
    return _render_scalar(key)


def _dump_lines(value: Any) -> list[str]:
    try:
        text = yaml.safe_dump(
            value,
            default_flow_style=False,
            sort_keys=False,
            allow_unicode=True,
            width=1_000_000,
        )
    except yaml.YAMLError as exc:
        raise YamlPatchError("value cannot be written as YAML") from exc
    return text.splitlines()


def _indent(lines: Sequence[str], columns: int) -> list[str]:
    pad = " " * columns
    return [pad + line if line else line for line in lines]


def _is_collection(value: Any) -> bool:
    return isinstance(value, (dict, list))


# --------------------------------------------------------------------------- node helpers


def _compose(text: str) -> Node | None:
    try:
        root = yaml.compose(text, Loader=yaml.SafeLoader)
    except yaml.YAMLError as exc:
        raise YamlPatchError("file is not valid YAML") from exc
    seen: set[int] = set()

    def walk(node: Node) -> None:
        if id(node) in seen:
            raise YamlPatchError("anchors and aliases are not supported")
        seen.add(id(node))
        if isinstance(node, MappingNode):
            for key_node, value_node in node.value:
                walk(key_node)
                walk(value_node)
        elif isinstance(node, SequenceNode):
            for item in node.value:
                walk(item)

    if root is not None:
        walk(root)
    return root


def _find(root: Node, path: Path) -> tuple[Node, Node | None]:
    """Return ``(node, key_node)`` for a path; ``key_node`` is the mapping key, if any."""
    node: Node = root
    key_node: Node | None = None
    for step in path:
        if isinstance(node, MappingNode) and isinstance(step, str):
            for candidate_key, candidate_value in node.value:
                if isinstance(candidate_key, ScalarNode) and candidate_key.value == step:
                    key_node, node = candidate_key, candidate_value
                    break
            else:
                raise YamlPatchError(f"path {path!r} not found")
        elif isinstance(node, SequenceNode) and isinstance(step, int):
            try:
                node, key_node = node.value[step], None
            except IndexError as exc:
                raise YamlPatchError(f"path {path!r} not found") from exc
        else:
            raise YamlPatchError(f"path {path!r} not found")
    return node, key_node


def _end_line(node: Node) -> int:
    """Return the last line (0-based) holding content of ``node``."""
    if isinstance(node, ScalarNode):
        end = node.end_mark
        if end.column == 0 and end.line > node.start_mark.line:
            return end.line - 1
        return end.line
    if getattr(node, "flow_style", False):
        return node.end_mark.line
    if isinstance(node, MappingNode):
        if not node.value:
            return node.start_mark.line
        key_node, value_node = node.value[-1]
        return max(key_node.end_mark.line, _end_line(value_node))
    if isinstance(node, SequenceNode):
        if not node.value:
            return node.start_mark.line
        return _end_line(node.value[-1])
    return node.end_mark.line


def _is_flow(node: Node) -> bool:
    return bool(getattr(node, "flow_style", False))


def _equal(left: Any, right: Any) -> bool:
    """Type-aware equality so ``True`` never equals ``1``."""
    if isinstance(left, dict) and isinstance(right, dict):
        return left.keys() == right.keys() and all(_equal(left[key], right[key]) for key in left)
    if isinstance(left, list) and isinstance(right, list):
        return len(left) == len(right) and all(_equal(a, b) for a, b in zip(left, right, strict=True))
    return type(left) is type(right) and left == right


# --------------------------------------------------------------------------- diffing


def _first_diff(node: Node, old: Any, new: Any, path: Path) -> Operation | None:
    """Find one edit that moves ``old`` toward ``new``; ``None`` when they are equal."""
    if _equal(old, new):
        return None
    if isinstance(node, MappingNode) and not _is_flow(node) and isinstance(old, dict) and isinstance(new, dict):
        for key in old:
            if key not in new:
                return ("delete_key", path, key)
        for key in old:
            child, _ = _find(node, (key,))
            difference = _first_diff(child, old[key], new[key], (*path, key))
            if difference is not None:
                return difference
        for key in new:
            if key not in old:
                return ("add_key", path, key, new[key])
        return None
    if (
        isinstance(node, SequenceNode)
        and not _is_flow(node)
        and isinstance(old, list)
        and isinstance(new, list)
        and old
        and all(isinstance(item, dict) for item in old)
        and all(isinstance(item, dict) for item in new)
    ):
        for index in range(min(len(old), len(new))):
            difference = _first_diff(node.value[index], old[index], new[index], (*path, index))
            if difference is not None:
                return difference
        if len(new) < len(old):
            return ("remove_item", path, len(old) - 1)
        return ("append_item", path, new[len(old)])
    if (
        isinstance(old, list)
        and isinstance(new, list)
        and not old
        and new
        and all(isinstance(item, dict) for item in new)
    ):
        # An empty list such as ``calendars: []`` grows into a block sequence one item at a time.
        return ("append_item", path, new[0])
    return ("replace_node", path, new)


# --------------------------------------------------------------------------- applying


def _apply(text: str, root: Node, operation: Operation, newline: str) -> str:
    kind = operation[0]
    if kind == "replace_node":
        return _apply_replace(text, root, operation[1], operation[2], newline)
    if kind == "add_key":
        return _apply_add_key(text, root, operation[1], operation[2], operation[3], newline)
    if kind == "delete_key":
        return _apply_delete_key(text, root, operation[1], operation[2])
    if kind == "append_item":
        return _apply_append_item(text, root, operation[1], operation[2], newline)
    if kind == "remove_item":
        return _apply_remove_item(text, root, operation[1], operation[2])
    raise YamlPatchError(f"unknown operation {kind!r}")


def _apply_replace(text: str, root: Node, path: Path, value: Any, newline: str) -> str:
    node, key_node = _find(root, path)
    start, end = node.start_mark.index, node.end_mark.index
    if isinstance(node, ScalarNode):
        zero_width = end == start
        prefix = " " if zero_width else ""
        if _is_collection(value):
            rendered = json.dumps(value, ensure_ascii=False)
        else:
            rendered = _render_scalar(value, quoted=bool(node.style))
        return f"{text[:start]}{prefix}{rendered}{text[end:]}"
    if _is_flow(node):
        rendered = json.dumps(value, ensure_ascii=False) if _is_collection(value) else _render_scalar(value)
        return f"{text[:start]}{rendered}{text[end:]}"
    if not _is_collection(value):
        raise YamlPatchError("cannot replace a block collection with a scalar")
    first, last = node.start_mark.line, _end_line(node)
    if not value:
        token = "[]" if isinstance(value, list) else "{}"
        return _mark_empty(_delete_lines(text, first, last), key_node, token)
    lines = _indent(_dump_lines(value), node.start_mark.column)
    all_lines = _split_lines(text)
    all_lines[first : last + 1] = [line + newline for line in lines]
    return "".join(all_lines)


def _apply_add_key(text: str, root: Node, path: Path, key: str, value: Any, newline: str) -> str:
    node, _ = _find(root, path)
    if not isinstance(node, MappingNode) or _is_flow(node):
        raise YamlPatchError("can only add keys to a block mapping")
    column = node.start_mark.column
    if _is_collection(value) and value:
        lines = _indent(_dump_lines({key: value}), column)
    else:
        if isinstance(value, list):
            rendered = "[]"
        elif isinstance(value, dict):
            rendered = "{}"
        else:
            rendered = _render_scalar(value)
        lines = [" " * column + f"{_render_key(key)}: {rendered}"]
    return _insert_after_line(text, _end_line(node), lines, newline)


def _apply_delete_key(text: str, root: Node, path: Path, key: str) -> str:
    node, key_node_of_mapping = _find(root, path)
    if not isinstance(node, MappingNode) or _is_flow(node):
        raise YamlPatchError("can only delete keys from a block mapping")
    for candidate_key, candidate_value in node.value:
        if isinstance(candidate_key, ScalarNode) and candidate_key.value == key:
            first = candidate_key.start_mark.line
            last = max(candidate_key.end_mark.line, _end_line(candidate_value))
            result = _delete_lines(text, first, last)
            if len(node.value) == 1 and path:
                result = _mark_empty(result, key_node_of_mapping, "{}")
            return result
    raise YamlPatchError(f"key {key!r} not found")


def _apply_append_item(text: str, root: Node, path: Path, value: Any, newline: str) -> str:
    node, key_node = _find(root, path)
    item_lines = _dump_lines([value])
    empty_flow = isinstance(node, SequenceNode) and _is_flow(node) and not node.value
    if isinstance(node, ScalarNode) or empty_flow:
        if key_node is None:
            raise YamlPatchError("cannot add the first item without a key")
        start, end = node.start_mark.index, node.end_mark.index
        stripped = text[:start].rstrip(" ")
        text = stripped + text[end:]
        return _insert_after_line(
            text,
            node.start_mark.line,
            _indent(item_lines, key_node.start_mark.column),
            newline,
        )
    if not isinstance(node, SequenceNode) or _is_flow(node) or not node.value:
        raise YamlPatchError("can only append to a block sequence")
    first = node.value[0]
    line_text = _split_lines(text)[first.start_mark.line]
    dash_column = line_text[: first.start_mark.column].rfind("-")
    if dash_column < 0:
        raise YamlPatchError("unsupported sequence layout")
    return _insert_after_line(text, _end_line(node), _indent(item_lines, dash_column), newline)


def _apply_remove_item(text: str, root: Node, path: Path, index: int) -> str:
    node, key_node = _find(root, path)
    if not isinstance(node, SequenceNode) or _is_flow(node):
        raise YamlPatchError("can only remove items from a block sequence")
    item = node.value[index]
    result = _delete_lines(text, item.start_mark.line, _end_line(item))
    if len(node.value) == 1:
        result = _mark_empty(result, key_node, "[]")
    return result


def _append_root(text: str, new_data: Mapping[str, Any], newline: str) -> str:
    """Append a mapping to a file that holds no data yet (empty or comments only)."""
    lines = _dump_lines(dict(new_data))
    if text and not text.endswith("\n"):
        text += newline
    return text + "".join(line + newline for line in lines)


# --------------------------------------------------------------------------- public API


def _get(data: Any, path: Path) -> Any:
    for step in path:
        data = data[step]
    return data


def patch_yaml(
    text: str,
    new_data: Any,
    *,
    origins: Mapping[Path, Sequence[int | None]] | None = None,
) -> str:
    """Return ``text`` edited so that it parses to ``new_data``, keeping comments.

    ``origins`` maps the path of a list (for example ``("calendars",)``) to one
    entry per item of the new list: the item's index in the current file, or
    ``None`` for a newly added item. Items that are no longer referenced are
    removed; the remaining ones must keep their relative order.
    """
    newline = _newline(text)
    current = text
    try:
        old = yaml.safe_load(current)
    except yaml.YAMLError as exc:
        raise YamlPatchError("file is not valid YAML") from exc

    for path, mapping in (origins or {}).items():
        existing = _get(old, path) if old is not None else []
        kept = [index for index in mapping if index is not None]
        if kept != sorted(set(kept)) or any(not 0 <= index < len(existing) for index in kept):
            raise YamlPatchError("items cannot be reordered")
        for index in reversed([i for i in range(len(existing)) if i not in kept]):
            root = _compose(current)
            if root is None:
                raise YamlPatchError("file has no data")
            current = _apply_remove_item(current, root, path, index)

    for _ in range(MAX_STEPS):
        root = _compose(current)
        old = yaml.safe_load(current)
        if root is None:
            if new_data in (None, {}):
                break
            if isinstance(new_data, dict):
                current = _append_root(current, new_data, newline)
                continue
            raise YamlPatchError("file has no data to edit")
        operation = _first_diff(root, old, new_data, ())
        if operation is None:
            break
        current = _apply(current, root, operation, newline)
    else:
        raise YamlPatchError("too many edits needed")

    try:
        result = yaml.safe_load(current)
    except yaml.YAMLError as exc:
        raise YamlPatchError("edit produced invalid YAML") from exc
    if not (_equal(result, new_data) or (result is None and new_data == {})):
        raise YamlPatchError("edit could not be applied safely")
    return current
