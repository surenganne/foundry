"""Wake-target preview of an idea. Port of src/services/wake-preview.service.ts (previewIdeaWakeTarget).

Callers: app/api/ideas.py (GET /api/ideas/{uuid}/wake-preview). No existing Python equivalent (searched app/services).
Reads Idea (assignee, project, cwd columns) and, through daemon_connection / project_agent_cwd, the assignee agent's
connections and the caller's project cwd preference. Outcome is "pick" | "auto_pin" | "direct".
"""

from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.schema import Idea
from app.services.actor_identity import resolve_assignee_agent_uuid
from app.services.daemon_connection import list_connections_for_agent
from app.services.project_agent_cwd import resolve_project_agent_cwd_target


def _candidate(c: dict[str, Any]) -> dict[str, Any]:
    return {
        "connectionUuid": c["uuid"],
        "agentInstanceUuid": c.get("agentInstanceUuid"),
        "host": c["host"],
        "cwd": c["cwd"],
        "effectiveStatus": c["effectiveStatus"],
    }


async def preview_idea_wake_target(
    session: AsyncSession, company: str, idea_uuid: str, user_uuid: str | None = None
) -> dict[str, Any] | None:
    idea = (
        await session.execute(
            select(
                Idea.assigneeType, Idea.assigneeUuid, Idea.projectUuid, Idea.cwdSource, Idea.cwdHost, Idea.runtimeCwd
            ).where(Idea.uuid == idea_uuid, Idea.companyUuid == company)
        )
    ).first()
    if idea is None:
        return None
    agent = await resolve_assignee_agent_uuid(session, company, idea.assigneeType, idea.assigneeUuid)
    if not agent:
        return {"outcome": "direct", "assigneeAgentUuid": None, "onlineInstances": []}
    pinned = idea.assigneeType == "agent_instance"
    resolved = (
        await resolve_project_agent_cwd_target(
            session,
            company,
            user_uuid,
            idea.projectUuid,
            agent,
            registered_instance_uuid=idea.assigneeUuid if pinned else None,
            registered_source="project_fixed" if idea.cwdSource == "project_fixed" else None,
            registered_host=idea.cwdHost,
            registered_runtime_cwd=idea.runtimeCwd,
        )
        if user_uuid
        else None
    )
    online = [c for c in await list_connections_for_agent(session, company, agent) if c["effectiveStatus"] == "online"]
    base = {"assigneeAgentUuid": agent, "onlineInstances": [_candidate(c) for c in online]}
    if (resolved is not None and resolved["source"] == "project_fixed") or pinned:
        return {"outcome": "direct", **base} | ({"resolvedTarget": resolved} if resolved else {})
    if not online:
        return {"outcome": "direct", **base}
    return {"outcome": "auto_pin" if len(online) == 1 else "pick", **base}
