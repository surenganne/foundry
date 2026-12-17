"""Live MCP `tools/list` over HTTP must equal the profile snapshot in contract/mcp-tools.legacy.json.

The seeded agent has role pm_agent and no custom permissions, so it must see exactly the `preset:pm_agent` tool set.
"""
import json
import os
from pathlib import Path

import httpx

SNAPSHOT = Path(__file__).resolve().parents[2] / "contract" / "mcp-tools.legacy.json"
HEADERS = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}


def _rpc(client: httpx.Client, api_key: str, payload: dict) -> dict:
    resp = client.post("/api/mcp", json=payload, headers={**HEADERS, "Authorization": f"Bearer {api_key}"})
    assert resp.status_code == 200, resp.text[:300]
    if "text/event-stream" in resp.headers.get("content-type", ""):
        data = [json.loads(line[5:]) for line in resp.text.splitlines() if line.startswith("data:")]
        return data[-1]
    return resp.json()


def test_tools_list_matches_snapshot(runner):
    api_key = os.environ["E2E_API_KEY"]
    client = httpx.Client(base_url=os.environ.get("E2E_BASE_URL", "http://localhost:18637"), timeout=30)
    _rpc(client, api_key, {"jsonrpc": "2.0", "id": 1, "method": "initialize",
                           "params": {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "e2e", "version": "0"}}})
    live = _rpc(client, api_key, {"jsonrpc": "2.0", "id": 2, "method": "tools/list"})["result"]["tools"]
    expected = json.loads(SNAPSHOT.read_text())["profiles"]["preset:pm_agent"]["tools"]
    key = lambda t: t["name"]
    assert [t["name"] for t in sorted(live, key=key)] == [t["name"] for t in expected]
    for got, want in zip(sorted(live, key=key), expected):
        assert got["inputSchema"] == want["inputSchema"], f"inputSchema differs for {want['name']}"
        assert (got.get("description") or None) == want["description"], f"description differs for {want['name']}"
