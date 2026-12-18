"""Deleting projects, with their cascading deletes.

The schema has no database foreign keys, so referential integrity and cascading deletes are enforced in the service
layer: Project -> Idea, Document, Task, Proposal, Activity, ProjectMember, ProjectAgentTeam,
ProjectAgentCwdPreference; Task -> TaskDependency (both directions), AcceptanceCriterion, SessionTaskCheckin.
ElaborationRound/Question and Comment rows carry no relation to Project in the schema and are intentionally left
alone. Call inside the caller's transaction, after its permission checks.
"""

from collections.abc import Sequence

from sqlalchemy import delete, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.schema import (
    AcceptanceCriterion,
    Activity,
    Document,
    ExternalLink,
    Idea,
    IntegrationOutbox,
    IntegrationProjectLink,
    Project,
    ProjectAgentCwdPreference,
    ProjectAgentTeam,
    ProjectMember,
    Proposal,
    SessionTaskCheckin,
    Task,
    TaskDependency,
)

_BY_PROJECT = (Idea, Document, Task, Proposal, Activity, ProjectMember, ProjectAgentTeam, ProjectAgentCwdPreference)


async def detach_idea_lineage_for_projects(
    session: AsyncSession, company_uuid: str, project_uuids: Sequence[str]
) -> int:
    """Orphan every child idea whose parent lives in a project being deleted (the parent link is a Restrict)."""
    if not project_uuids:
        return 0
    parents = select(Idea.uuid).where(Idea.projectUuid.in_(project_uuids))
    result = await session.execute(
        update(Idea)
        .where(Idea.companyUuid == company_uuid, Idea.parentUuid.is_not(None), Idea.parentUuid.in_(parents))
        .values(parentUuid=None)
        .execution_options(synchronize_session=False)
    )
    return int(result.rowcount or 0)  # type: ignore[attr-defined]


async def delete_projects_cascade(session: AsyncSession, project_uuids: Sequence[str]) -> None:
    if not project_uuids:
        return
    task_uuids = select(Task.uuid).where(Task.projectUuid.in_(project_uuids))
    await session.execute(
        delete(TaskDependency).where(
            or_(TaskDependency.taskUuid.in_(task_uuids), TaskDependency.dependsOnUuid.in_(task_uuids))
        )
    )
    await session.execute(delete(AcceptanceCriterion).where(AcceptanceCriterion.taskUuid.in_(task_uuids)))
    await session.execute(delete(SessionTaskCheckin).where(SessionTaskCheckin.taskUuid.in_(task_uuids)))
    # connectors: the vendor-side webhook is left to expire (the route answers 401 once the link is gone)
    await session.execute(delete(ExternalLink).where(ExternalLink.entityUuid.in_(task_uuids)))
    await session.execute(delete(IntegrationOutbox).where(IntegrationOutbox.entityUuid.in_(task_uuids)))
    await session.execute(delete(IntegrationProjectLink).where(IntegrationProjectLink.projectUuid.in_(project_uuids)))
    for model in _BY_PROJECT:
        await session.execute(delete(model).where(model.projectUuid.in_(project_uuids)))
    await session.execute(delete(Project).where(Project.uuid.in_(project_uuids)))
