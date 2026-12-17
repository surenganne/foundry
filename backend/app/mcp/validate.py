"""Validate tool arguments against a tool's JSON Schema with zod v4 wording.

Legacy validates with zod and the MCP SDK reports `Invalid arguments for tool X: <issue> at <path>` per issue. The
catalog only keeps the JSON Schema, so the zod messages are reproduced from it. Pinned by golden 60: missing string /
number / array and a bad enum. Other keyword messages (length, range, uuid, pattern) follow zod v4 wording but are not
pinned by a golden. Unknown properties are ignored (zod strips them).
"""

import re
from typing import Any


def _received(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int | float):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "array"
    return "object"


def _type_ok(kind: str, value: Any) -> bool:
    if kind == "string":
        return isinstance(value, str)
    if kind == "integer":
        return isinstance(value, int | float) and not isinstance(value, bool) and float(value).is_integer()
    if kind == "number":
        return isinstance(value, int | float) and not isinstance(value, bool)
    if kind == "boolean":
        return isinstance(value, bool)
    if kind == "array":
        return isinstance(value, list)
    if kind == "object":
        return isinstance(value, dict)
    if kind == "null":
        return value is None
    return True


def _enum_message(options: list[Any]) -> str:
    return "Invalid option: expected one of " + "|".join(f'"{o}"' if isinstance(o, str) else str(o) for o in options)


def _check(schema: dict[str, Any], value: Any, path: list[str], out: list[tuple[list[str], str]]) -> None:
    if "anyOf" in schema or "oneOf" in schema:
        branches = schema.get("anyOf") or schema.get("oneOf") or []
        for branch in branches:
            trial: list[tuple[list[str], str]] = []
            _check(branch, value, path, trial)
            if not trial:
                return
        out.append((path, "Invalid input"))
        return
    if "const" in schema:
        if value != schema["const"]:
            out.append((path, f"Invalid input: expected {schema['const']!r}"))
        return
    kind = schema.get("type")
    if isinstance(kind, list):
        kind = next((k for k in kind if _type_ok(k, value)), kind[0])
    if "enum" in schema:
        if value not in schema["enum"]:
            out.append((path, _enum_message(schema["enum"])))
        return
    if kind and not _type_ok(kind, value):
        is_number = isinstance(value, int | float) and not isinstance(value, bool)
        if kind == "integer" and is_number:
            out.append((path, "Invalid input: expected int, received number"))
        else:
            shown = "number" if kind == "integer" else kind
            out.append((path, f"Invalid input: expected {shown}, received {_received(value)}"))
        return
    if kind == "string":
        _check_string(schema, value, path, out)
    elif kind in ("number", "integer"):
        if "minimum" in schema and value < schema["minimum"]:
            out.append((path, f"Too small: expected number to be >={schema['minimum']}"))
        if "maximum" in schema and value > schema["maximum"]:
            out.append((path, f"Too big: expected number to be <={schema['maximum']}"))
    elif kind == "array":
        if "minItems" in schema and len(value) < schema["minItems"]:
            out.append((path, f"Too small: expected array to have >={schema['minItems']} items"))
        if "maxItems" in schema and len(value) > schema["maxItems"]:
            out.append((path, f"Too big: expected array to have <={schema['maxItems']} items"))
        if isinstance(schema.get("items"), dict):
            for i, item in enumerate(value):
                _check(schema["items"], item, [*path, str(i)], out)
    elif kind == "object":
        _check_object(schema, value, path, out)


def _check_string(schema: dict[str, Any], value: str, path: list[str], out: list[tuple[list[str], str]]) -> None:
    if "minLength" in schema and len(value) < schema["minLength"]:
        out.append((path, f"Too small: expected string to have >={schema['minLength']} characters"))
    if "maxLength" in schema and len(value) > schema["maxLength"]:
        out.append((path, f"Too big: expected string to have <={schema['maxLength']} characters"))
    if "pattern" in schema:
        if not re.search(schema["pattern"], value):
            label = (
                "Invalid UUID"
                if schema.get("format") == "uuid"
                else f"Invalid string: must match pattern /{schema['pattern']}/"
            )
            out.append((path, label))
    elif schema.get("format") == "uuid" and not re.fullmatch(
        r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}", value
    ):
        out.append((path, "Invalid UUID"))


def _check_object(
    schema: dict[str, Any], value: dict[str, Any], path: list[str], out: list[tuple[list[str], str]]
) -> None:
    required = set(schema.get("required", []))
    for key, sub in (schema.get("properties") or {}).items():
        if key not in value:
            if key in required:
                if isinstance(sub, dict) and "anyOf" in sub:  # zod reports a missing union via its first branch
                    sub = next((b for b in sub["anyOf"] if b.get("type") != "null"), sub["anyOf"][0])
                kind = sub.get("type") if isinstance(sub, dict) else None
                if isinstance(kind, list):
                    kind = next((k for k in kind if k != "null"), kind[0])
                if isinstance(sub, dict) and "enum" in sub:
                    out.append(([*path, key], _enum_message(sub["enum"])))
                else:
                    shown = "number" if kind == "integer" else (kind if isinstance(kind, str) else "input")
                    out.append(([*path, key], f"Invalid input: expected {shown}, received undefined"))
            continue
        _check(sub, value[key], [*path, key], out)


def validate_arguments(schema: dict[str, Any], arguments: Any) -> list[str]:
    """Issue lines `<message> at <path>` (path omitted at the root); empty when valid."""
    out: list[tuple[list[str], str]] = []
    _check(schema, arguments if arguments is not None else {}, [], out)
    return [f"{msg} at {'.'.join(p)}" if p else msg for p, msg in out]


def normalize_arguments(schema: dict[str, Any], value: Any) -> Any:
    """What zod's parse returns: defaults filled in and unknown object keys dropped (recursively)."""
    if isinstance(value, dict) and isinstance(schema.get("properties"), dict):
        out: dict[str, Any] = {}
        for key, sub in schema["properties"].items():
            if key in value:
                out[key] = normalize_arguments(sub, value[key]) if isinstance(sub, dict) else value[key]
            elif isinstance(sub, dict) and "default" in sub:
                out[key] = sub["default"]
        return out
    if isinstance(value, list) and isinstance(schema.get("items"), dict):
        return [normalize_arguments(schema["items"], v) for v in value]
    return value
