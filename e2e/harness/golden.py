"""Golden recordings: structural diff with an explicit, reviewable accepted-diffs list."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent.parent
GOLDEN_DIR = HERE / "golden"
SCENARIO_DIR = HERE / "scenarios"
ACCEPTED = GOLDEN_DIR / "accepted-diffs.json"  # [{"scenario","step","path","reason"}]; every entry needs owner approval


def diff(expected: Any, actual: Any, path: str = "") -> list[str]:
    if type(expected) is not type(actual):
        return [f"{path or '<root>'}: type {type(expected).__name__} != {type(actual).__name__} ({expected!r} vs {actual!r})"]
    if isinstance(expected, dict):
        out: list[str] = []
        for k in sorted(set(expected) | set(actual)):
            if k not in actual:
                out.append(f"{path}.{k}: missing in actual")
            elif k not in expected:
                out.append(f"{path}.{k}: unexpected in actual")
            else:
                out += diff(expected[k], actual[k], f"{path}.{k}")
        return out
    if isinstance(expected, list):
        out = [f"{path}: length {len(expected)} != {len(actual)}"] if len(expected) != len(actual) else []
        for i, (e, a) in enumerate(zip(expected, actual)):
            out += diff(e, a, f"{path}[{i}]")
        return out
    return [] if expected == actual else [f"{path}: {expected!r} != {actual!r}"]


def compare(golden: dict, actual: dict) -> list[str]:
    accepted = json.loads(ACCEPTED.read_text()) if ACCEPTED.exists() else []
    allowed = {(a["scenario"], a["step"], a["path"]) for a in accepted}
    out: list[str] = []
    g_steps, a_steps = golden["steps"], actual["steps"]
    if [s["id"] for s in g_steps] != [s["id"] for s in a_steps]:
        return [f"step ids differ: {[s['id'] for s in g_steps]} vs {[s['id'] for s in a_steps]}"]
    for g, a in zip(g_steps, a_steps):
        for d in diff(g, a, g["id"]):
            step_path = d.split(":", 1)[0].split(".", 1)
            key = (golden["scenario"], g["id"], "." + step_path[1] if len(step_path) > 1 else "")
            if key not in allowed:
                out.append(d)
    return out


def scenarios() -> list[dict]:
    return [json.loads(p.read_text()) for p in sorted(SCENARIO_DIR.glob("[0-9]*.json"))]


def constants() -> dict[str, str]:
    return json.loads((SCENARIO_DIR / "constants.json").read_text())
