"""Bounded MCP collection payloads. Port of the runtime helpers in src/mcp/tools/collection-contract.ts.

Callers: app/mcp/tools.py (list / aggregate tool handlers). No existing Python equivalent (searched app/). Pure
functions over JSON-like dicts; sizes are measured on the pretty-printed UTF-8 text (2-space indent) like legacy.
Constants: page default 1, page size default 20 (max 100), 65,536-byte payload cap, summary text 256 code points.
"""

import copy
import json
from collections.abc import Iterable, Sequence
from typing import Any

DEFAULT_PAGE = 1
DEFAULT_PAGE_SIZE = 20
MAX_PAGE_SIZE = 100
MAX_COLLECTION_JSON_BYTES = 65_536
SUMMARY_TEXT_CODE_POINTS = 256
PREVIEW_TEXT_CODE_POINTS = 512
AGGREGATE_LONG_TEXT_CODE_POINTS = 4_096


class CollectionPayloadTooLargeError(Exception):
    code = "MCP_COLLECTION_ROW_TOO_LARGE"

    def __init__(self, collection_key: str) -> None:
        super().__init__(
            f"A single {collection_key} summary cannot fit within the {MAX_COLLECTION_JSON_BYTES}-byte "
            "MCP collection limit"
        )
        self.collection_key = collection_key

    def to_json(self) -> dict[str, Any]:
        return {
            "error": {
                "code": self.code,
                "message": str(self),
                "collectionKey": self.collection_key,
                "maxBytes": MAX_COLLECTION_JSON_BYTES,
            }
        }


def dumps(value: Any) -> str:
    """JSON.stringify(value, null, 2): two-space indent, unescaped unicode."""
    return json.dumps(value, indent=2, ensure_ascii=False)


def _size(value: Any) -> int:
    return len(dumps(value).encode("utf-8"))


def truncate_code_points(value: str, limit: int = SUMMARY_TEXT_CODE_POINTS) -> str:
    if limit < 3:
        raise ValueError("Truncation limit must be an integer of at least 3")
    return value if len(value) <= limit else f"{value[: limit - 3]}..."


def compact_collection_row(
    value: Any, keys: Sequence[str], text_keys: Sequence[str] = ("title", "name", "label")
) -> dict[str, Any]:
    if not isinstance(value, dict):
        return {}
    row: dict[str, Any] = {}
    for key in keys:
        if key not in value:
            continue
        field = value[key]
        row[key] = truncate_code_points(field) if isinstance(field, str) and key in text_keys else field
    return row


def build_bounded_collection(
    *,
    collection_key: str,
    rows: Iterable[Any],
    total: int,
    page: int = DEFAULT_PAGE,
    page_size: int = DEFAULT_PAGE_SIZE,
    extra: dict[str, Any] | None = None,
    max_bytes: int = MAX_COLLECTION_JSON_BYTES,
) -> dict[str, Any]:
    """`{<key>: rows, returned, page, pageSize, total, ...extra}`, dropping trailing rows until it fits."""
    source = list(rows)
    emitted = list(source)

    def build() -> dict[str, Any]:
        return {
            collection_key: emitted,
            "returned": len(emitted),
            "page": page,
            "pageSize": page_size,
            "total": total,
            **(extra or {}),
        }

    payload = build()
    while emitted and _size(payload) > max_bytes:
        emitted.pop()
        payload = build()
    if (source and not emitted) or _size(payload) > max_bytes:
        raise CollectionPayloadTooLargeError(collection_key)
    return payload


_AGGREGATE_KEYS = frozenset({"ideas", "tasks", "notifications", "recentActivities"})


def _collect_arrays(value: Any, arrays: list[list[Any]], parent_key: str | None = None) -> None:
    if isinstance(value, list):
        if parent_key in _AGGREGATE_KEYS:
            arrays.append(value)
        for item in value:
            _collect_arrays(item, arrays)
    elif isinstance(value, dict):
        for key, child in value.items():
            _collect_arrays(child, arrays, key)


def serialize_bounded_aggregate(value: Any, max_bytes: int = MAX_COLLECTION_JSON_BYTES) -> str:
    """Pretty JSON of an aggregate; long agent persona text is cut, then the longest known array is trimmed."""
    doc = copy.deepcopy(value)
    agent = doc.get("agent") if isinstance(doc, dict) else None
    if isinstance(agent, dict):
        for key in ("persona", "systemPrompt"):
            if isinstance(agent.get(key), str):
                agent[key] = truncate_code_points(agent[key], AGGREGATE_LONG_TEXT_CODE_POINTS)
    arrays: list[list[Any]] = []
    _collect_arrays(doc, arrays)
    text = dumps(doc)
    while len(text.encode("utf-8")) > max_bytes:
        candidates = [rows for rows in arrays if rows]
        if not candidates:
            raise CollectionPayloadTooLargeError("aggregate")
        max(candidates, key=len).pop()
        text = dumps(doc)
    return text
