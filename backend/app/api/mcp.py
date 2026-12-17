"""POST /api/mcp: stateless MCP over Streamable HTTP. Port of src/app/api/mcp/route.ts plus the SDK transport rules.

Callers: app/main.py. Auth is an agent API key only (`Authorization: Bearer fnd_...` or the bare key); failures use
legacy's `{error}` body, not the usual envelope. Replies are SSE (`event: message`) like the SDK; a POST with only
notifications is 202. `x-foundry-project-group` scopes the request to the group's visible projects
(priority over `x-foundry-project`).
"""

import json
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, Response
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.api_key import KEY_PREFIX, validate_api_key
from app.auth.context import AgentAuthContext
from app.auth.dependencies import SessionDep
from app.auth.permissions import compute_effective_permissions
from app.mcp import tools  # noqa: F401  (registers the tool handlers)
from app.mcp.server import McpContext, handle_message
from app.models.schema import Project
from app.services.project_access import AccessScope, accessible_project_uuids, get_group_access
from app.services.project_group_mutation import group_auth

router = APIRouter()
_CORS = {
    "Access-Control-Allow-Origin": "*",
    "Access-Control-Allow-Methods": "POST, OPTIONS",
    "Access-Control-Allow-Headers": "Content-Type, Authorization, mcp-session-id, mcp-protocol-version",
}


def _rpc_error(status: int, code: int, message: str) -> JSONResponse:
    return JSONResponse({"jsonrpc": "2.0", "error": {"code": code, "message": message}, "id": None}, status_code=status)


def _api_key(header: str | None) -> str | None:
    if not header:
        return None
    if header.startswith("Bearer "):
        return header[7:]
    return header if header.startswith(KEY_PREFIX) else None


async def _authenticate(session: AsyncSession, header: str | None) -> AgentAuthContext | JSONResponse:
    key = _api_key(header)
    if not key:
        return JSONResponse({"error": "Missing or invalid API key"}, status_code=401)
    result = await validate_api_key(session, key)
    if not result.valid or result.key is None:
        return JSONResponse({"error": result.error or "Invalid API key"}, status_code=401)
    agent = result.key.agent
    return AgentAuthContext(
        company_uuid=agent.companyUuid,
        actor_uuid=agent.uuid,
        agent_name=agent.name,
        roles=list(agent.roles or []),
        permissions=compute_effective_permissions(agent.roles, agent.permissions),
        owner_uuid=agent.ownerUuid,
    )


def _sse(messages: list[dict[str, Any]]) -> Response:
    body = "".join(
        f"event: message\ndata: {json.dumps(m, separators=(',', ':'), ensure_ascii=False)}\n\n" for m in messages
    )
    headers = {
        "Content-Type": "text/event-stream",
        "Cache-Control": "no-cache, no-transform",
        "Connection": "keep-alive",
    }
    return Response(body, headers=headers)  # no charset suffix, like the SDK


@router.post("/mcp")
async def mcp_post(request: Request, session: SessionDep) -> Response:
    auth = await _authenticate(session, request.headers.get("authorization"))
    if isinstance(auth, JSONResponse):
        return auth
    group_uuid = request.headers.get("x-foundry-project-group")
    group_projects: list[str] | None = None
    if group_uuid:  # takes priority over x-foundry-project: the group's projects this agent can see
        scope = AccessScope(session, group_auth(auth.company_uuid, auth))
        if (await get_group_access(scope, group_uuid)).group is None:
            return JSONResponse({"error": "Project group not found"}, status_code=404)
        children = (
            await session.execute(
                select(Project.uuid).where(Project.companyUuid == auth.company_uuid, Project.groupUuid == group_uuid)
            )
        ).scalars()
        visible = set(await accessible_project_uuids(scope))
        group_projects = [u for u in children if u in visible]
    accept = request.headers.get("accept", "")
    if "application/json" not in accept or "text/event-stream" not in accept:
        return _rpc_error(406, -32000, "Not Acceptable: Client must accept both application/json and text/event-stream")
    if "application/json" not in request.headers.get("content-type", ""):
        return _rpc_error(415, -32000, "Unsupported Media Type: Content-Type must be application/json")
    try:
        payload = json.loads((await request.body()).decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return _rpc_error(400, -32700, "Parse error: Invalid JSON")
    batch = payload if isinstance(payload, list) else [payload]
    if not batch or not all(isinstance(m, dict) and m.get("jsonrpc") == "2.0" for m in batch):
        return _rpc_error(400, -32700, "Parse error: Invalid JSON-RPC message")
    header = request.headers.get("x-foundry-project")
    project_uuids = [s.strip() for s in header.split(",") if s.strip()] if header and not group_uuid else None
    if group_projects is not None:
        project_uuids = group_projects
    ctx = McpContext(session, auth, project_uuids)
    replies = [r for r in [await handle_message(ctx, m) for m in batch] if r is not None]
    if not replies:
        return Response(status_code=202)
    return _sse(replies)


@router.delete("/mcp")
async def mcp_delete() -> Response:
    return Response(status_code=405)


@router.options("/mcp")
async def mcp_options() -> Response:
    return Response(status_code=204, headers=_CORS)
