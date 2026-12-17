"""Unified search across tasks, ideas, proposals, documents, projects and project groups.

Port of src/services/search.service.ts. Callers: app/api/search.py. Read-only. Visibility comes from the access engine
(accessible projects / groups), then the scope narrows it: "project" keeps one project, "group" keeps the group's
projects and only that group. A canonical-UUID query first tries an exact id lookup across the requested types and
returns those hits (empty snippet) when any exist. Otherwise it is a case-insensitive substring match (ILIKE) on title
plus body, newest first, per-type `limit`, merged by updatedAt desc and cut to `limit`; counts are per-type totals.
"""

import re
from typing import Any

from sqlalchemy import ColumnElement, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute

from app.auth.context import AgentAuthContext, UserAuthContext
from app.core.response import to_iso
from app.models.schema import Document, Idea, Project, ProjectGroup, Proposal, Task
from app.services.project_access import (
    AccessScope,
    accessible_group_clause,
    accessible_project_uuids,
    get_group_access,
)
from app.services.project_group_mutation import group_auth

ALL_TYPES = ("task", "idea", "proposal", "document", "project", "project_group")
_COUNT_KEY = {
    "task": "tasks",
    "idea": "ideas",
    "proposal": "proposals",
    "document": "documents",
    "project": "projects",
    "project_group": "projectGroups",
}
_UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.IGNORECASE)

# entity type -> (model, body column, status column)
_PROJECT_SCOPED: dict[str, tuple[Any, str, str]] = {
    "task": (Task, "description", "status"),
    "idea": (Idea, "content", "status"),
    "proposal": (Proposal, "description", "status"),
    "document": (Document, "content", "type"),
}

Actor = UserAuthContext | AgentAuthContext


def empty_counts() -> dict[str, int]:
    return dict.fromkeys(_COUNT_KEY.values(), 0)


def snippet_of(text: str | None, query: str, max_length: int = 100) -> str:
    """~100 chars around the first match (JS string semantics: UTF-16 units are approximated by code points)."""
    if not text:
        return ""
    idx = text.lower().find(query.lower())
    if idx == -1:
        return text[:max_length] + ("..." if len(text) > max_length else "")
    start = max(0, idx - max_length // 2)
    if start > 0:
        space = text.rfind(" ", 0, start + 10 + 1)  # lastIndexOf(" ", start + 10)
        if start < space < start + 20:
            start = space + 1
    out = text[start : start + max_length]
    if start > 0:
        out = "..." + out
    if start + max_length < len(text):
        out += "..."
    return out.strip()


def _result(
    kind: str, row: Any, title: str, snippet: str, status: str, project: tuple[str, str] | None
) -> dict[str, Any]:
    return {
        "entityType": kind,
        "uuid": row.uuid,
        "title": title,
        "snippet": snippet,
        "status": status,
        "projectUuid": project[0] if project else None,
        "projectName": project[1] if project else None,
        "updatedAt": to_iso(row.updatedAt),
    }


def _like(column: InstrumentedAttribute[Any], query: str) -> ColumnElement[bool]:
    return column.ilike(f"%{query}%")


async def _project_names(session: AsyncSession, uuids: set[str]) -> dict[str, str]:
    if not uuids:
        return {}
    rows = await session.execute(select(Project.uuid, Project.name).where(Project.uuid.in_(uuids)))
    return dict(rows.all())


async def _search_type(
    session: AsyncSession,
    kind: str,
    company_uuid: str,
    query: str,
    project_uuids: list[str],
    group_uuid: str | None,
    group_clause: ColumnElement[bool],
    limit: int,
) -> tuple[list[dict[str, Any]], int]:
    if kind in _PROJECT_SCOPED:
        model, body, status_col = _PROJECT_SCOPED[kind]
        where = [
            model.companyUuid == company_uuid,
            or_(_like(model.title, query), _like(getattr(model, body), query)),
            model.projectUuid.in_(project_uuids),
        ]
        total = await session.scalar(select(func.count()).select_from(model).where(*where)) or 0
        rows = (await session.scalars(select(model).where(*where).order_by(model.updatedAt.desc()).limit(limit))).all()
        names = await _project_names(session, {r.projectUuid for r in rows})
        return [
            _result(
                kind,
                r,
                r.title,
                snippet_of(getattr(r, body) or r.title, query),
                getattr(r, status_col),
                (r.projectUuid, names.get(r.projectUuid, "")),
            )
            for r in rows
        ], total
    if kind == "project":
        where = [
            Project.companyUuid == company_uuid,
            or_(_like(Project.name, query), _like(Project.description, query)),
            Project.uuid.in_(project_uuids),
        ]
        total = await session.scalar(select(func.count()).select_from(Project).where(*where)) or 0
        projects = (
            await session.scalars(select(Project).where(*where).order_by(Project.updatedAt.desc()).limit(limit))
        ).all()
        return [
            _result(kind, p, p.name, snippet_of(p.description or p.name, query), "active", None) for p in projects
        ], total
    where = [
        group_clause,
        ProjectGroup.companyUuid == company_uuid,
        or_(_like(ProjectGroup.name, query), _like(ProjectGroup.description, query)),
    ]
    if group_uuid:
        where.append(ProjectGroup.uuid == group_uuid)
    total = await session.scalar(select(func.count()).select_from(ProjectGroup).where(*where)) or 0
    groups = (
        await session.scalars(select(ProjectGroup).where(*where).order_by(ProjectGroup.updatedAt.desc()).limit(limit))
    ).all()
    return [_result(kind, g, g.name, snippet_of(g.description or g.name, query), "active", None) for g in groups], total


async def _exact(
    session: AsyncSession,
    kinds: list[str],
    company_uuid: str,
    uuid: str,
    scope: str,
    project_uuids: list[str],
    group_uuid: str | None,
    group_clause: ColumnElement[bool],
) -> dict[str, Any] | None:
    results: list[dict[str, Any]] = []
    for kind in kinds:
        if kind in _PROJECT_SCOPED:
            model, _, status_col = _PROJECT_SCOPED[kind]
            row = await session.scalar(
                select(model).where(
                    model.uuid == uuid, model.companyUuid == company_uuid, model.projectUuid.in_(project_uuids)
                )
            )
            if row:
                name = (await _project_names(session, {row.projectUuid})).get(row.projectUuid, "")
                results.append(_result(kind, row, row.title, "", getattr(row, status_col), (row.projectUuid, name)))
        elif kind == "project":
            if uuid in project_uuids:
                p = await session.scalar(
                    select(Project).where(Project.uuid == uuid, Project.companyUuid == company_uuid)
                )
                if p:
                    results.append(_result(kind, p, p.name, "", "active", None))
        elif scope != "project" and not (group_uuid and uuid != group_uuid):
            g = await session.scalar(
                select(ProjectGroup).where(
                    group_clause, ProjectGroup.uuid == uuid, ProjectGroup.companyUuid == company_uuid
                )
            )
            if g:
                results.append(_result(kind, g, g.name, "", "active", None))
    if not results:
        return None
    counts = empty_counts()
    for r in results:
        counts[_COUNT_KEY[r["entityType"]]] += 1
    return {"results": results, "counts": counts}


async def search(
    session: AsyncSession,
    auth: Actor,
    query: str,
    scope: str,
    scope_uuid: str | None,
    entity_types: list[str] | None,
    limit: int,
) -> dict[str, Any]:
    access = AccessScope(session, group_auth(auth.company_uuid, auth))
    group_clause = await accessible_group_clause(access)
    kinds = [t for t in (entity_types or ALL_TYPES) if scope != "project" or t != "project_group"]
    project_uuids = await accessible_project_uuids(access)
    group_uuid: str | None = None
    if scope == "project" and scope_uuid:
        project_uuids = [u for u in project_uuids if u == scope_uuid]
        if not project_uuids:
            return {"results": [], "counts": empty_counts()}
    elif scope == "group" and scope_uuid:
        if (await get_group_access(access, scope_uuid)).group is None:
            return {"results": [], "counts": empty_counts()}
        in_group = set(
            (
                await session.scalars(
                    select(Project.uuid).where(
                        Project.companyUuid == auth.company_uuid, Project.groupUuid == scope_uuid
                    )
                )
            ).all()
        )
        project_uuids = [u for u in project_uuids if u in in_group]
        group_uuid = scope_uuid
    if _UUID.match(query):
        exact = await _exact(
            session, kinds, auth.company_uuid, query.lower(), scope, project_uuids, group_uuid, group_clause
        )
        if exact:
            return exact
    merged: list[dict[str, Any]] = []
    counts = empty_counts()
    for kind in kinds:
        rows, total = await _search_type(
            session, kind, auth.company_uuid, query, project_uuids, group_uuid, group_clause, limit
        )
        merged.extend(rows)
        counts[_COUNT_KEY[kind]] = total
    merged.sort(key=lambda r: r["updatedAt"], reverse=True)  # ISO-8601 Z strings sort chronologically; sort is stable
    return {"results": merged[:limit], "counts": counts}
