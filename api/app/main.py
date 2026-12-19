"""Application factory. `uvicorn app.main:app`."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api import (
    admin_companies,
    admin_local_companies,
    agent_connections,
    agent_teams,
    agents,
    api_keys,
    assignments,
    auth,
    auth_sso,
    comments,
    daemon,
    daemon_directory,
    daemon_sessions,
    demo_data,
    documents,
    entities,
    events,
    events_notifications,
    health,
    ideas,
    identity,
    integrations,
    mcp,
    mentionables,
    notifications,
    project_agent_cwds,
    project_groups,
    project_team,
    project_views,
    project_visits,
    projects,
    proposal_drafts,
    proposals,
    pull_requests,
    references,
    research,
    review_queue,
    search,
    sessions,
    task_actions,
    tasks,
    workspace_users,
)
from app.auth.throttle import AuthThrottle
from app.config import Settings, get_settings
from app.core.body_limit import BodyLimitMiddleware
from app.core.errors import install_error_handlers
from app.core.event_bus import event_bus
from app.core.logging import configure_logging
from app.core.redis import build_redis
from app.core.request_context import RequestContextMiddleware
from app.db import build_database
from app.integrations import registry as integration_registry
from app.integrations.crypto import Crypto
from app.services import (
    daemon_cli_sessions,
    daemon_connection,
    daemon_turns,
    integration_sync,
    notification_listener,
)
from app.services.integration_worker import IntegrationWorker


def _install_connection_hooks(sessions: async_sessionmaker[AsyncSession]) -> None:
    """A (re)registering daemon settles its old generation's orphaned turns and binds unbound CLI sessions."""

    async def reconcile(company: str, connection: str) -> None:
        async with sessions() as s:
            await daemon_turns.reconcile_orphan_turns(s, company, connection)

    async def bind(company: str, connection: str) -> None:
        async with sessions() as s:
            await daemon_cli_sessions.bind_unbound_cli_sessions_for_connection(s, company, connection)

    daemon_connection.ReconcileOrphanTurns = reconcile
    daemon_connection.BindCliSessions = bind


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.LOG_LEVEL)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        # Singletons (db pool, redis, event bus) start here.
        app.state.db = build_database(settings)
        app.state.redis = build_redis(settings)
        app.state.throttle = AuthThrottle(app.state.redis)
        stop_listener = notification_listener.install(app.state.db.sessions) if app.state.db is not None else None
        event_bus.attach_redis(app.state.redis)
        if app.state.db is not None:
            _install_connection_hooks(app.state.db.sessions)
        integration_registry.load_builtin()
        stop_integration_listener = None
        integration_worker = None
        if app.state.db is not None and Crypto.from_settings(settings) is not None:
            stop_integration_listener = integration_sync.install(app.state.db.sessions, settings)
            integration_worker = IntegrationWorker(app.state.db.sessions, settings)
            integration_worker.start()
        relay = asyncio.create_task(event_bus.run_subscriber(app.state.redis)) if app.state.redis is not None else None
        try:
            yield
        finally:
            event_bus.attach_redis(None)
            daemon_connection.BindCliSessions = daemon_connection.ReconcileOrphanTurns = None
            if relay is not None:
                relay.cancel()
                await asyncio.gather(relay, return_exceptions=True)
            if integration_worker is not None:
                await integration_worker.stop()
            if stop_integration_listener is not None:
                stop_integration_listener()
            if stop_listener is not None:
                stop_listener()
            if app.state.redis is not None:
                await app.state.redis.aclose()
            if app.state.db is not None:
                await app.state.db.close()

    app = FastAPI(
        title="Foundry API",
        lifespan=lifespan,
        docs_url="/api/docs" if settings.FOUNDRY_API_DOCS else None,
        redoc_url=None,
        openapi_url="/api/openapi.json" if settings.FOUNDRY_API_DOCS else None,
    )
    app.state.settings = settings
    app.state.db = None  # also valid when the lifespan has not run (e.g. in tests)
    app.add_middleware(BodyLimitMiddleware, max_bytes=settings.MAX_REQUEST_BODY_BYTES)
    app.add_middleware(RequestContextMiddleware)
    install_error_handlers(app, settings)

    @app.middleware("http")
    async def no_store_for_mention_resolve(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        response = await call_next(request)
        if request.url.path == "/api/mentionables/resolve":
            response.headers["Cache-Control"] = "no-store"  # set on every outcome, auth failures included
        return response

    app.include_router(health.router, prefix="/api")
    app.include_router(auth.router, prefix="/api")
    app.include_router(auth_sso.router, prefix="/api")
    app.include_router(identity.router, prefix="/api")
    app.include_router(admin_local_companies.router, prefix="/api")  # before /{uuid} so "local" is never a uuid
    app.include_router(admin_companies.router, prefix="/api")
    app.include_router(workspace_users.router, prefix="/api")
    app.include_router(demo_data.router, prefix="/api")
    app.include_router(agent_teams.router, prefix="/api")
    app.include_router(agents.router, prefix="/api")
    app.include_router(project_agent_cwds.router, prefix="/api")
    app.include_router(project_team.router, prefix="/api")
    app.include_router(daemon_directory.router, prefix="/api")
    app.include_router(daemon.router, prefix="/api")
    app.include_router(daemon_sessions.router, prefix="/api")
    app.include_router(sessions.router, prefix="/api")
    app.include_router(project_views.router, prefix="/api")
    app.include_router(project_visits.router, prefix="/api")
    app.include_router(notifications.router, prefix="/api")
    app.include_router(entities.router, prefix="/api")
    app.include_router(agent_connections.router, prefix="/api")
    app.include_router(references.router, prefix="/api")
    app.include_router(mentionables.router, prefix="/api")
    app.include_router(mcp.router, prefix="/api")
    app.include_router(events.router, prefix="/api")
    app.include_router(events_notifications.router, prefix="/api")
    app.include_router(search.router, prefix="/api")
    app.include_router(review_queue.router, prefix="/api")
    app.include_router(api_keys.router, prefix="/api")
    app.include_router(comments.router, prefix="/api")
    app.include_router(documents.router, prefix="/api")
    app.include_router(ideas.router, prefix="/api")
    app.include_router(integrations.router, prefix="/api")
    app.include_router(project_groups.router, prefix="/api")
    app.include_router(projects.router, prefix="/api")
    app.include_router(pull_requests.router, prefix="/api")
    app.include_router(proposals.router, prefix="/api")
    app.include_router(proposal_drafts.router, prefix="/api")
    app.include_router(task_actions.router, prefix="/api")
    app.include_router(assignments.router, prefix="/api")
    app.include_router(research.router, prefix="/api")
    app.include_router(tasks.router, prefix="/api")
    return app


app = create_app()
