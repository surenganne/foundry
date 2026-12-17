"""MCP transport, tool catalog gating and argument validation (golden 60 / contract snapshot are the e2e oracles)."""

import json
from pathlib import Path
from typing import Any

import pytest

from app.mcp.server import list_tools
from app.mcp.validate import validate_arguments

SNAPSHOT = Path(__file__).resolve().parents[2] / "contract" / "mcp-tools.legacy.json"
PROFILES = json.loads(SNAPSHOT.read_text())["profiles"] if SNAPSHOT.exists() else {}


@pytest.mark.skipif(not PROFILES, reason="contract snapshot not present")
@pytest.mark.parametrize("profile", list(PROFILES))
def test_tool_visibility_matches_every_legacy_profile(profile: str) -> None:
    data = PROFILES[profile]
    live = {t["name"]: t for t in list_tools(data["permissions"])}
    assert sorted(live) == [t["name"] for t in data["tools"]]
    for want in data["tools"]:
        assert live[want["name"]]["inputSchema"] == want["inputSchema"]
        assert live[want["name"]]["description"] == want["description"]


def test_validation_messages_follow_zod_wording() -> None:
    schema: dict[str, Any] = {
        "type": "object",
        "properties": {
            "kind": {"type": "string", "enum": ["a", "b"]},
            "name": {"type": "string"},
            "round": {"type": "integer"},
            "items": {"type": "array", "items": {"type": "string"}},
        },
        "required": ["kind", "name", "round", "items"],
    }
    assert validate_arguments(schema, {}) == [
        'Invalid option: expected one of "a"|"b" at kind',
        "Invalid input: expected string, received undefined at name",
        "Invalid input: expected number, received undefined at round",
        "Invalid input: expected array, received undefined at items",
    ]
    assert validate_arguments(schema, {"kind": "a", "name": 3, "round": 1, "items": ["x", 2]}) == [
        "Invalid input: expected string, received number at name",
        "Invalid input: expected string, received number at items.1",
    ]
    assert validate_arguments(schema, {"kind": "a", "name": "n", "round": 1, "items": []}) == []
