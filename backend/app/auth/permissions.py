"""Permission bits and role presets. Port of src/lib/authz/{types,presets,permissions}.ts — keep identical.

15 bits = 5 resources x 3 actions. Effective permissions = presets of the agent's roles UNION its custom bits.
Order matters only for output stability: JS Sets iterate in insertion order, so we do too.
"""

from collections.abc import Iterable

RESOURCES = ("idea", "proposal", "document", "task", "project")
ACTIONS = ("read", "write", "admin")
ALL_PERMISSIONS: tuple[str, ...] = tuple(f"{r}:{a}" for r in RESOURCES for a in ACTIONS)
_VALID = frozenset(ALL_PERMISSIONS)

ROLE_PRESETS: dict[str, tuple[str, ...]] = {
    "developer_agent": ("idea:read", "proposal:read", "document:read", "project:read", "task:read", "task:write"),
    "pm_agent": (
        "idea:read",
        "idea:write",
        "proposal:read",
        "proposal:write",
        "document:read",
        "document:write",
        "task:read",
        "task:write",
        "project:read",
        "project:write",
    ),
    "admin_agent": ALL_PERMISSIONS,
}


def is_valid_permission(value: str) -> bool:
    return value in _VALID


def compute_effective_permissions(roles: Iterable[str] | None, custom: Iterable[str] | None) -> list[str]:
    result: dict[str, None] = {}
    for role in roles or ():
        normalized = role if role.endswith("_agent") else f"{role}_agent"
        for p in ROLE_PRESETS.get(normalized, ()):
            result[p] = None
    for p in custom or ():
        if is_valid_permission(p):
            result[p] = None
    return list(result)
