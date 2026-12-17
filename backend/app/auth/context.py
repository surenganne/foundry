"""Authentication contexts. Port of src/types/auth.ts. Every request resolves to exactly one of these."""

from dataclasses import dataclass, field
from typing import Literal


@dataclass(frozen=True)
class UserAuthContext:
    company_uuid: str
    actor_uuid: str
    email: str | None = None
    name: str | None = None
    auth_type: Literal["local", "oidc"] | None = None
    workspace_admin: bool = False
    local_auth_enabled: bool = False
    type: Literal["user"] = "user"


@dataclass(frozen=True)
class AgentAuthContext:
    company_uuid: str
    actor_uuid: str
    agent_name: str
    roles: list[str] = field(default_factory=list)
    permissions: list[str] = field(default_factory=list)
    owner_uuid: str | None = None
    type: Literal["agent"] = "agent"


@dataclass(frozen=True)
class SuperAdminAuthContext:
    email: str
    type: Literal["super_admin"] = "super_admin"


AuthContext = UserAuthContext | AgentAuthContext | SuperAdminAuthContext
