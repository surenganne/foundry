"""GET /agent-connections. Port of src/app/api/agent-connections/route.ts.
Caller: app/main.py router registration. An agent sees its own daemon connections;
a user sees those of the agents they own.
"""

from typing import Annotated

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse

from app.auth.context import AgentAuthContext, AuthContext, UserAuthContext
from app.auth.dependencies import SessionDep, require_auth
from app.core.response import errors, success
from app.services import daemon_connection

router = APIRouter()
AuthDep = Annotated[AuthContext, Depends(require_auth)]


@router.get("/agent-connections")
async def list_agent_connections(session: SessionDep, auth: AuthDep) -> JSONResponse:
    if isinstance(auth, AgentAuthContext):
        rows = await daemon_connection.list_connections_for_agent(session, auth.company_uuid, auth.actor_uuid)
    elif isinstance(auth, UserAuthContext):
        rows = await daemon_connection.list_connections_for_owner(session, auth.company_uuid, auth.actor_uuid)
    else:
        return errors.forbidden("Authenticated company actor is required")
    return success({"connections": rows})
