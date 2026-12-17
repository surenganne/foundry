"""MCP presence emission and tool-call logging (ports of src/mcp/tools/presence.ts and tool-logger.ts).

Callers: `server._call_tool`. Presence goes out only for resources the central access gate already authorized.
Deliberate deviation from legacy logging: parameter *values* are never logged (they can hold PII or secrets); only
the parameter names are.
"""

import logging
import time
from typing import Any

from app.auth.context import AgentAuthContext
from app.core.event_bus import event_bus

log = logging.getLogger("app.mcp.tool")

ENTITY_UUID_FIELDS = {"taskUuid": "task", "ideaUuid": "idea", "proposalUuid": "proposal", "documentUuid": "document"}
TARGET_TYPES = {"task", "idea", "proposal", "document"}
VIEW_PREFIXES = ("foundry_get_", "foundry_list_", "foundry_search")


def classify_action(tool: str) -> str:
    return "view" if tool.startswith(VIEW_PREFIXES) else "mutate"


def detect_resource(params: dict[str, Any], tool: str) -> dict[str, str] | None:
    draft = params.get("draftUuid") if isinstance(params.get("draftUuid"), str) else None
    for field, entity in ENTITY_UUID_FIELDS.items():
        if isinstance(params.get(field), str):
            found = {"entityType": entity, "entityUuid": params[field]}
            if draft and entity == "proposal":
                found |= {"subEntityType": "draft", "subEntityUuid": draft}
            return found
    target_type = params.get("targetType")
    if isinstance(params.get("targetUuid"), str) and isinstance(target_type, str) and target_type in TARGET_TYPES:
        found = {"entityType": target_type, "entityUuid": params["targetUuid"]}
        if "comment" in tool:
            found["subEntityType"] = "comment"
        return found
    return None


def emit_for_call(tool: str, params: dict[str, Any], authorized: list[dict[str, str]], auth: AgentAuthContext) -> None:
    resource = detect_resource(params, tool)
    if resource:
        hit = next(
            (
                r
                for r in authorized
                if r["entityType"] == resource["entityType"] and r["entityUuid"] == resource["entityUuid"]
            ),
            None,
        )
        project = hit["projectUuid"] if hit else None
    else:  # reference edits / session-only calls: presence on the first authorized parent entity
        hit = next((r for r in authorized if r["entityType"] in ENTITY_UUID_FIELDS.values()), None)
        resource = {"entityType": hit["entityType"], "entityUuid": hit["entityUuid"]} if hit else None
        project = hit["projectUuid"] if hit else None
    if not resource or not project:
        return
    try:
        event_bus.emit_presence(
            {
                "companyUuid": auth.company_uuid,
                "projectUuid": project,
                **resource,
                "agentUuid": auth.actor_uuid,
                "agentName": auth.agent_name or "Unknown Agent",
                "action": classify_action(tool),
                "timestamp": int(time.time() * 1000),
            }
        )
    except Exception:
        log.warning("Failed to emit presence event", exc_info=True)


def log_call(tool: str, params: dict[str, Any], auth: AgentAuthContext, started: float, result: dict[str, Any]) -> None:
    duration = int((time.monotonic() - started) * 1000)
    fields = {"tool": tool, "agent": auth.actor_uuid, "params": sorted(params), "durationMs": duration}
    if result.get("isError"):
        text = " ".join(c.get("text", "") for c in result.get("content", []) if c.get("type") == "text")
        log.warning("MCP tool business rejection %s error=%s", fields, text[:500])
    else:
        log.debug("MCP tool call %s", fields)
