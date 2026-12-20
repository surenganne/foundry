"""SQLAlchemy models for the 43 Foundry tables.

Hand-maintained and checked against the Alembic migrations (PostgreSQL 17) by tests/test_schema_drift.py. Column names
are camelCase.

The schema has no database foreign keys; referential integrity and cascades are enforced in the service layer. Do not
add ForeignKey() here without a migration.
"""

# ruff: noqa
from typing import Optional
import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Double,
    Index,
    Integer,
    PrimaryKeyConstraint,
    String,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, TIMESTAMP
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class AcceptanceCriterion(Base):
    __tablename__ = "AcceptanceCriterion"
    __table_args__ = (
        PrimaryKeyConstraint("id", name="AcceptanceCriterion_pkey"),
        Index("AcceptanceCriterion_taskUuid_idx", "taskUuid"),
        Index("AcceptanceCriterion_uuid_key", "uuid", unique=True),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    uuid: Mapped[str] = mapped_column(Text, nullable=False)
    taskUuid: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    required: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    devStatus: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'pending'::text"))
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'pending'::text"))
    sortOrder: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    createdAt: Mapped[datetime.datetime] = mapped_column(
        TIMESTAMP(precision=3), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    updatedAt: Mapped[datetime.datetime] = mapped_column(TIMESTAMP(precision=3), nullable=False)
    devEvidence: Mapped[Optional[str]] = mapped_column(Text)
    devMarkedByType: Mapped[Optional[str]] = mapped_column(Text)
    devMarkedBy: Mapped[Optional[str]] = mapped_column(Text)
    devMarkedAt: Mapped[Optional[datetime.datetime]] = mapped_column(TIMESTAMP(precision=3))
    evidence: Mapped[Optional[str]] = mapped_column(Text)
    markedByType: Mapped[Optional[str]] = mapped_column(Text)
    markedBy: Mapped[Optional[str]] = mapped_column(Text)
    markedAt: Mapped[Optional[datetime.datetime]] = mapped_column(TIMESTAMP(precision=3))


class Activity(Base):
    __tablename__ = "Activity"
    __table_args__ = (
        PrimaryKeyConstraint("id", name="Activity_pkey"),
        Index("Activity_companyUuid_idx", "companyUuid"),
        Index("Activity_createdAt_idx", "createdAt"),
        Index("Activity_projectUuid_idx", "projectUuid"),
        Index("Activity_targetType_targetUuid_idx", "targetType", "targetUuid"),
        Index("Activity_uuid_key", "uuid", unique=True),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    uuid: Mapped[str] = mapped_column(Text, nullable=False)
    actorType: Mapped[str] = mapped_column(Text, nullable=False)
    action: Mapped[str] = mapped_column(Text, nullable=False)
    createdAt: Mapped[datetime.datetime] = mapped_column(
        TIMESTAMP(precision=3), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    actorUuid: Mapped[str] = mapped_column(Text, nullable=False)
    companyUuid: Mapped[str] = mapped_column(Text, nullable=False)
    projectUuid: Mapped[str] = mapped_column(Text, nullable=False)
    targetType: Mapped[str] = mapped_column(Text, nullable=False)
    targetUuid: Mapped[str] = mapped_column(Text, nullable=False)
    value: Mapped[Optional[object]] = mapped_column(JSONB)
    sessionName: Mapped[Optional[str]] = mapped_column(Text)
    sessionUuid: Mapped[Optional[str]] = mapped_column(Text)


class Agent(Base):
    __tablename__ = "Agent"
    __table_args__ = (
        PrimaryKeyConstraint("id", name="Agent_pkey"),
        Index("Agent_companyUuid_idx", "companyUuid"),
        Index("Agent_ownerUuid_idx", "ownerUuid"),
        Index("Agent_uuid_key", "uuid", unique=True),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    uuid: Mapped[str] = mapped_column(Text, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    createdAt: Mapped[datetime.datetime] = mapped_column(
        TIMESTAMP(precision=3), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    companyUuid: Mapped[str] = mapped_column(Text, nullable=False)
    roles: Mapped[Optional[list[str]]] = mapped_column(ARRAY(Text()), server_default=text("ARRAY['developer'::text]"))
    lastActiveAt: Mapped[Optional[datetime.datetime]] = mapped_column(TIMESTAMP(precision=3))
    ownerUuid: Mapped[Optional[str]] = mapped_column(Text)
    persona: Mapped[Optional[str]] = mapped_column(Text)
    systemPrompt: Mapped[Optional[str]] = mapped_column(Text)
    permissions: Mapped[Optional[list[str]]] = mapped_column(ARRAY(Text()), server_default=text("ARRAY[]::text[]"))


class AgentInstance(Base):
    __tablename__ = "AgentInstance"
    __table_args__ = (
        PrimaryKeyConstraint("id", name="AgentInstance_pkey"),
        Index("AgentInstance_agentUuid_idx", "agentUuid"),
        Index(
            "AgentInstance_companyUuid_agentUuid_host_cwd_key", "companyUuid", "agentUuid", "host", "cwd", unique=True
        ),
        Index("AgentInstance_companyUuid_idx", "companyUuid"),
        Index("AgentInstance_uuid_key", "uuid", unique=True),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    uuid: Mapped[str] = mapped_column(Text, nullable=False)
    companyUuid: Mapped[str] = mapped_column(Text, nullable=False)
    agentUuid: Mapped[str] = mapped_column(Text, nullable=False)
    host: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''::text"))
    createdAt: Mapped[datetime.datetime] = mapped_column(
        TIMESTAMP(precision=3), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    updatedAt: Mapped[datetime.datetime] = mapped_column(TIMESTAMP(precision=3), nullable=False)
    cwd: Mapped[Optional[str]] = mapped_column(Text)


class AgentSession(Base):
    __tablename__ = "AgentSession"
    __table_args__ = (
        PrimaryKeyConstraint("id", name="AgentSession_pkey"),
        Index("AgentSession_agentUuid_idx", "agentUuid"),
        Index("AgentSession_companyUuid_idx", "companyUuid"),
        Index("AgentSession_lastActiveAt_idx", "lastActiveAt"),
        Index("AgentSession_status_idx", "status"),
        Index("AgentSession_uuid_key", "uuid", unique=True),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    uuid: Mapped[str] = mapped_column(Text, nullable=False)
    companyUuid: Mapped[str] = mapped_column(Text, nullable=False)
    agentUuid: Mapped[str] = mapped_column(Text, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'active'::text"))
    lastActiveAt: Mapped[datetime.datetime] = mapped_column(
        TIMESTAMP(precision=3), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    createdAt: Mapped[datetime.datetime] = mapped_column(
        TIMESTAMP(precision=3), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    updatedAt: Mapped[datetime.datetime] = mapped_column(TIMESTAMP(precision=3), nullable=False)
    description: Mapped[Optional[str]] = mapped_column(Text)


class AgentTeam(Base):
    __tablename__ = "AgentTeam"
    __table_args__ = (
        PrimaryKeyConstraint("uuid", name="AgentTeam_pkey"),
        Index("AgentTeam_companyUuid_ownerUuid_idx", "companyUuid", "ownerUuid"),
        Index("AgentTeam_ownerUuid_idx", "ownerUuid"),
    )

    uuid: Mapped[str] = mapped_column(Text, primary_key=True)
    companyUuid: Mapped[str] = mapped_column(Text, nullable=False)
    ownerUuid: Mapped[str] = mapped_column(Text, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''::text"))
    createdAt: Mapped[datetime.datetime] = mapped_column(
        TIMESTAMP(precision=3), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    updatedAt: Mapped[datetime.datetime] = mapped_column(TIMESTAMP(precision=3), nullable=False)


class AgentTeamMember(Base):
    __tablename__ = "AgentTeamMember"
    __table_args__ = (
        PrimaryKeyConstraint("uuid", name="AgentTeamMember_pkey"),
        Index("AgentTeamMember_agentUuid_idx", "agentUuid"),
        Index("AgentTeamMember_teamUuid_role_agentUuid_key", "teamUuid", "role", "agentUuid", unique=True),
    )

    uuid: Mapped[str] = mapped_column(Text, primary_key=True)
    teamUuid: Mapped[str] = mapped_column(Text, nullable=False)
    agentUuid: Mapped[str] = mapped_column(Text, nullable=False)
    role: Mapped[str] = mapped_column(Text, nullable=False)


class ApiKey(Base):
    __tablename__ = "ApiKey"
    __table_args__ = (
        PrimaryKeyConstraint("id", name="ApiKey_pkey"),
        Index("ApiKey_agentUuid_idx", "agentUuid"),
        Index("ApiKey_companyUuid_idx", "companyUuid"),
        Index("ApiKey_keyHash_key", "keyHash", unique=True),
        Index("ApiKey_uuid_key", "uuid", unique=True),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    uuid: Mapped[str] = mapped_column(Text, nullable=False)
    keyHash: Mapped[str] = mapped_column(Text, nullable=False)
    keyPrefix: Mapped[str] = mapped_column(Text, nullable=False)
    createdAt: Mapped[datetime.datetime] = mapped_column(
        TIMESTAMP(precision=3), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    agentUuid: Mapped[str] = mapped_column(Text, nullable=False)
    companyUuid: Mapped[str] = mapped_column(Text, nullable=False)
    name: Mapped[Optional[str]] = mapped_column(Text)
    lastUsed: Mapped[Optional[datetime.datetime]] = mapped_column(TIMESTAMP(precision=3))
    expiresAt: Mapped[Optional[datetime.datetime]] = mapped_column(TIMESTAMP(precision=3))
    revokedAt: Mapped[Optional[datetime.datetime]] = mapped_column(TIMESTAMP(precision=3))


class Comment(Base):
    __tablename__ = "Comment"
    __table_args__ = (
        PrimaryKeyConstraint("id", name="Comment_pkey"),
        Index("Comment_companyUuid_idx", "companyUuid"),
        Index("Comment_targetType_targetUuid_idx", "targetType", "targetUuid"),
        Index("Comment_uuid_key", "uuid", unique=True),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    uuid: Mapped[str] = mapped_column(Text, nullable=False)
    targetType: Mapped[str] = mapped_column(Text, nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    authorType: Mapped[str] = mapped_column(Text, nullable=False)
    createdAt: Mapped[datetime.datetime] = mapped_column(
        TIMESTAMP(precision=3), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    updatedAt: Mapped[datetime.datetime] = mapped_column(TIMESTAMP(precision=3), nullable=False)
    authorUuid: Mapped[str] = mapped_column(Text, nullable=False)
    companyUuid: Mapped[str] = mapped_column(Text, nullable=False)
    targetUuid: Mapped[str] = mapped_column(Text, nullable=False)


class Company(Base):
    __tablename__ = "Company"
    __table_args__ = (PrimaryKeyConstraint("id", name="Company_pkey"), Index("Company_uuid_key", "uuid", unique=True))

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    uuid: Mapped[str] = mapped_column(Text, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    createdAt: Mapped[datetime.datetime] = mapped_column(
        TIMESTAMP(precision=3), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    oidcEnabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    updatedAt: Mapped[datetime.datetime] = mapped_column(TIMESTAMP(precision=3), nullable=False)
    localAuthEnabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    emailDomains: Mapped[Optional[list[str]]] = mapped_column(ARRAY(Text()), server_default=text("ARRAY[]::text[]"))
    oidcClientId: Mapped[Optional[str]] = mapped_column(Text)
    oidcIssuer: Mapped[Optional[str]] = mapped_column(Text)


class DaemonConnection(Base):
    __tablename__ = "DaemonConnection"
    __table_args__ = (
        PrimaryKeyConstraint("id", name="DaemonConnection_pkey"),
        Index("DaemonConnection_agentInstanceUuid_idx", "agentInstanceUuid"),
        Index(
            "DaemonConnection_agentUuid_clientType_host_cwd_key", "agentUuid", "clientType", "host", "cwd", unique=True
        ),
        Index("DaemonConnection_agentUuid_idx", "agentUuid"),
        Index("DaemonConnection_companyUuid_idx", "companyUuid"),
        Index("DaemonConnection_lastSeenAt_idx", "lastSeenAt"),
        Index("DaemonConnection_status_idx", "status"),
        Index("DaemonConnection_uuid_key", "uuid", unique=True),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    uuid: Mapped[str] = mapped_column(Text, nullable=False)
    companyUuid: Mapped[str] = mapped_column(Text, nullable=False)
    agentUuid: Mapped[str] = mapped_column(Text, nullable=False)
    clientType: Mapped[str] = mapped_column(Text, nullable=False)
    host: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''::text"))
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'online'::text"))
    connectedAt: Mapped[datetime.datetime] = mapped_column(
        TIMESTAMP(precision=3), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    lastSeenAt: Mapped[datetime.datetime] = mapped_column(
        TIMESTAMP(precision=3), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    createdAt: Mapped[datetime.datetime] = mapped_column(
        TIMESTAMP(precision=3), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    updatedAt: Mapped[datetime.datetime] = mapped_column(TIMESTAMP(precision=3), nullable=False)
    clientVersion: Mapped[Optional[str]] = mapped_column(Text)
    startedAt: Mapped[Optional[datetime.datetime]] = mapped_column(TIMESTAMP(precision=3))
    disconnectedAt: Mapped[Optional[datetime.datetime]] = mapped_column(TIMESTAMP(precision=3))
    cwd: Mapped[Optional[str]] = mapped_column(Text)
    agentInstanceUuid: Mapped[Optional[str]] = mapped_column(Text)
    launchMode: Mapped[Optional[str]] = mapped_column(Text)
    paused: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))


class DaemonDirectoryRequest(Base):
    __tablename__ = "DaemonDirectoryRequest"
    __table_args__ = (
        PrimaryKeyConstraint("id", name="DaemonDirectoryRequest_pkey"),
        Index("DaemonDirectoryRequest_agentUuid_idx", "agentUuid"),
        Index("DaemonDirectoryRequest_callerUserUuid_idx", "callerUserUuid"),
        Index(
            "DaemonDirectoryRequest_companyUuid_callerUserUuid_createdAt_idx",
            "companyUuid",
            "callerUserUuid",
            "createdAt",
        ),
        Index("DaemonDirectoryRequest_deadlineAt_idx", "deadlineAt"),
        Index("DaemonDirectoryRequest_targetConnectionUuid_status_idx", "targetConnectionUuid", "status"),
        Index("DaemonDirectoryRequest_uuid_key", "uuid", unique=True),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    uuid: Mapped[str] = mapped_column(Text, nullable=False)
    companyUuid: Mapped[str] = mapped_column(Text, nullable=False)
    callerUserUuid: Mapped[str] = mapped_column(Text, nullable=False)
    agentUuid: Mapped[str] = mapped_column(Text, nullable=False)
    targetConnectionUuid: Mapped[str] = mapped_column(Text, nullable=False)
    operation: Mapped[str] = mapped_column(Text, nullable=False)
    limit: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'pending'::text"))
    deadlineAt: Mapped[datetime.datetime] = mapped_column(TIMESTAMP(precision=3), nullable=False)
    createdAt: Mapped[datetime.datetime] = mapped_column(
        TIMESTAMP(precision=3), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    updatedAt: Mapped[datetime.datetime] = mapped_column(TIMESTAMP(precision=3), nullable=False)
    prefix: Mapped[Optional[str]] = mapped_column(Text)
    cwd: Mapped[Optional[str]] = mapped_column(Text)
    cursor: Mapped[Optional[str]] = mapped_column(Text)
    result: Mapped[Optional[object]] = mapped_column(JSONB)
    errorCode: Mapped[Optional[str]] = mapped_column(Text)
    completedAt: Mapped[Optional[datetime.datetime]] = mapped_column(TIMESTAMP(precision=3))


class DaemonExecution(Base):
    __tablename__ = "DaemonExecution"
    __table_args__ = (
        PrimaryKeyConstraint("id", name="DaemonExecution_pkey"),
        Index("DaemonExecution_companyUuid_agentUuid_idx", "companyUuid", "agentUuid"),
        Index(
            "DaemonExecution_connectionUuid_entityType_entityUuid_sessio_key",
            "connectionUuid",
            "entityType",
            "entityUuid",
            "sessionId",
            unique=True,
        ),
        Index("DaemonExecution_connectionUuid_status_idx", "connectionUuid", "status"),
        Index("DaemonExecution_uuid_key", "uuid", unique=True),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    uuid: Mapped[str] = mapped_column(Text, nullable=False)
    companyUuid: Mapped[str] = mapped_column(Text, nullable=False)
    agentUuid: Mapped[str] = mapped_column(Text, nullable=False)
    connectionUuid: Mapped[str] = mapped_column(Text, nullable=False)
    entityType: Mapped[str] = mapped_column(Text, nullable=False)
    entityUuid: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False)
    createdAt: Mapped[datetime.datetime] = mapped_column(
        TIMESTAMP(precision=3), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    updatedAt: Mapped[datetime.datetime] = mapped_column(TIMESTAMP(precision=3), nullable=False)
    sessionId: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''::text"))
    rootIdeaUuid: Mapped[Optional[str]] = mapped_column(Text)
    startedAt: Mapped[Optional[datetime.datetime]] = mapped_column(TIMESTAMP(precision=3))
    interruptedReason: Mapped[Optional[str]] = mapped_column(Text)
    directIdeaUuid: Mapped[Optional[str]] = mapped_column(Text)


class DaemonSession(Base):
    __tablename__ = "DaemonSession"
    __table_args__ = (
        PrimaryKeyConstraint("id", name="DaemonSession_pkey"),
        Index("DaemonSession_agentUuid_cliHost_idx", "agentUuid", "cliHost"),
        Index("DaemonSession_agentUuid_sessionId_key", "agentUuid", "sessionId", unique=True),
        Index("DaemonSession_companyUuid_agentUuid_idx", "companyUuid", "agentUuid"),
        Index("DaemonSession_originConnectionUuid_idx", "originConnectionUuid"),
        Index("DaemonSession_uuid_key", "uuid", unique=True),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    uuid: Mapped[str] = mapped_column(Text, nullable=False)
    companyUuid: Mapped[str] = mapped_column(Text, nullable=False)
    agentUuid: Mapped[str] = mapped_column(Text, nullable=False)
    sessionId: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'active'::text"))
    lastTurnAt: Mapped[datetime.datetime] = mapped_column(
        TIMESTAMP(precision=3), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    createdAt: Mapped[datetime.datetime] = mapped_column(
        TIMESTAMP(precision=3), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    updatedAt: Mapped[datetime.datetime] = mapped_column(TIMESTAMP(precision=3), nullable=False)
    totalInputTokens: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    totalOutputTokens: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    totalCacheCreationTokens: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    totalCacheReadTokens: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    continuable: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    directIdeaUuid: Mapped[Optional[str]] = mapped_column(Text)
    originConnectionUuid: Mapped[Optional[str]] = mapped_column(Text)
    title: Mapped[Optional[str]] = mapped_column(Text)
    backendSessionId: Mapped[Optional[str]] = mapped_column(Text)
    runtimeCwd: Mapped[Optional[str]] = mapped_column(Text)
    cliLeaseHolder: Mapped[Optional[str]] = mapped_column(Text)
    cliLeaseExpiresAt: Mapped[Optional[datetime.datetime]] = mapped_column(TIMESTAMP(precision=3))
    cliHost: Mapped[Optional[str]] = mapped_column(Text)
    cliCwd: Mapped[Optional[str]] = mapped_column(Text)


class DaemonSessionTurn(Base):
    __tablename__ = "DaemonSessionTurn"
    __table_args__ = (
        PrimaryKeyConstraint("id", name="DaemonSessionTurn_pkey"),
        Index("DaemonSessionTurn_admissionUuid_key", "admissionUuid", unique=True),
        Index("DaemonSessionTurn_sessionUuid_seq_key", "sessionUuid", "seq", unique=True),
        Index("DaemonSessionTurn_sessionUuid_status_idx", "sessionUuid", "status"),
        Index("DaemonSessionTurn_uuid_key", "uuid", unique=True),
        Index("DaemonSessionTurn_wakeNotificationUuid_key", "wakeNotificationUuid", unique=True),
        Index("DaemonSessionTurn_wakeTargetConnectionUuid_status_idx", "wakeTargetConnectionUuid", "status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    uuid: Mapped[str] = mapped_column(Text, nullable=False)
    sessionUuid: Mapped[str] = mapped_column(Text, nullable=False)
    seq: Mapped[int] = mapped_column(Integer, nullable=False)
    trigger: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'pending'::text"))
    createdAt: Mapped[datetime.datetime] = mapped_column(
        TIMESTAMP(precision=3), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    promptText: Mapped[Optional[str]] = mapped_column(Text)
    executionUuid: Mapped[Optional[str]] = mapped_column(Text)
    startedAt: Mapped[Optional[datetime.datetime]] = mapped_column(TIMESTAMP(precision=3))
    endedAt: Mapped[Optional[datetime.datetime]] = mapped_column(TIMESTAMP(precision=3))
    interruptedReason: Mapped[Optional[str]] = mapped_column(Text)
    relayError: Mapped[Optional[str]] = mapped_column(Text)
    usage: Mapped[Optional[object]] = mapped_column(JSONB)
    backendSessionId: Mapped[Optional[str]] = mapped_column(Text)
    operationPayload: Mapped[Optional[object]] = mapped_column(JSONB)
    wakeError: Mapped[Optional[object]] = mapped_column(JSONB)
    wakeContext: Mapped[Optional[object]] = mapped_column(JSONB)
    admissionUuid: Mapped[Optional[str]] = mapped_column(Text)
    admissionConnectionUuid: Mapped[Optional[str]] = mapped_column(Text)
    admissionTurnUuids: Mapped[Optional[object]] = mapped_column(JSONB)
    wakeNotificationUuid: Mapped[Optional[str]] = mapped_column(Text)
    wakeTargetConnectionUuid: Mapped[Optional[str]] = mapped_column(Text)
    wakeRuntimeCwd: Mapped[Optional[str]] = mapped_column(Text)
    drainedAt: Mapped[Optional[datetime.datetime]] = mapped_column(TIMESTAMP(precision=3))


class DaemonTranscriptMessage(Base):
    __tablename__ = "DaemonTranscriptMessage"
    __table_args__ = (
        PrimaryKeyConstraint("id", name="DaemonTranscriptMessage_pkey"),
        Index("DaemonTranscriptMessage_turnUuid_seq_idx", "turnUuid", "seq"),
        Index("DaemonTranscriptMessage_uuid_key", "uuid", unique=True),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    uuid: Mapped[str] = mapped_column(Text, nullable=False)
    turnUuid: Mapped[str] = mapped_column(Text, nullable=False)
    role: Mapped[str] = mapped_column(Text, nullable=False)
    text_: Mapped[str] = mapped_column("text", Text, nullable=False)
    seq: Mapped[int] = mapped_column(Integer, nullable=False)
    createdAt: Mapped[datetime.datetime] = mapped_column(
        TIMESTAMP(precision=3), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )


class Document(Base):
    __tablename__ = "Document"
    __table_args__ = (
        PrimaryKeyConstraint("id", name="Document_pkey"),
        Index("Document_companyUuid_idx", "companyUuid"),
        Index("Document_projectUuid_idx", "projectUuid"),
        Index("Document_proposalUuid_idx", "proposalUuid"),
        Index("Document_uuid_key", "uuid", unique=True),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    uuid: Mapped[str] = mapped_column(Text, nullable=False)
    type: Mapped[str] = mapped_column(Text, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"))
    createdAt: Mapped[datetime.datetime] = mapped_column(
        TIMESTAMP(precision=3), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    updatedAt: Mapped[datetime.datetime] = mapped_column(TIMESTAMP(precision=3), nullable=False)
    companyUuid: Mapped[str] = mapped_column(Text, nullable=False)
    createdByUuid: Mapped[str] = mapped_column(Text, nullable=False)
    projectUuid: Mapped[str] = mapped_column(Text, nullable=False)
    content: Mapped[Optional[str]] = mapped_column(Text)
    proposalUuid: Mapped[Optional[str]] = mapped_column(Text)


class ElaborationQuestion(Base):
    __tablename__ = "ElaborationQuestion"
    __table_args__ = (
        PrimaryKeyConstraint("id", name="ElaborationQuestion_pkey"),
        Index("ElaborationQuestion_roundUuid_idx", "roundUuid"),
        Index("ElaborationQuestion_roundUuid_questionId_key", "roundUuid", "questionId", unique=True),
        Index("ElaborationQuestion_uuid_key", "uuid", unique=True),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    uuid: Mapped[str] = mapped_column(Text, nullable=False)
    roundUuid: Mapped[str] = mapped_column(Text, nullable=False)
    questionId: Mapped[str] = mapped_column(Text, nullable=False)
    text_: Mapped[str] = mapped_column("text", Text, nullable=False)
    category: Mapped[str] = mapped_column(Text, nullable=False)
    options: Mapped[object] = mapped_column(JSONB, nullable=False)
    required: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    selectedOptionId: Mapped[Optional[str]] = mapped_column(Text)
    customText: Mapped[Optional[str]] = mapped_column(Text)
    answeredAt: Mapped[Optional[datetime.datetime]] = mapped_column(TIMESTAMP(precision=3))
    answeredByType: Mapped[Optional[str]] = mapped_column(Text)
    answeredByUuid: Mapped[Optional[str]] = mapped_column(Text)
    issueType: Mapped[Optional[str]] = mapped_column(Text)
    issueDescription: Mapped[Optional[str]] = mapped_column(Text)


class ElaborationRound(Base):
    __tablename__ = "ElaborationRound"
    __table_args__ = (
        PrimaryKeyConstraint("id", name="ElaborationRound_pkey"),
        Index("ElaborationRound_companyUuid_idx", "companyUuid"),
        Index("ElaborationRound_ideaUuid_idx", "ideaUuid"),
        Index("ElaborationRound_uuid_key", "uuid", unique=True),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    uuid: Mapped[str] = mapped_column(Text, nullable=False)
    companyUuid: Mapped[str] = mapped_column(Text, nullable=False)
    ideaUuid: Mapped[str] = mapped_column(Text, nullable=False)
    roundNumber: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'pending_answers'::text"))
    createdByType: Mapped[str] = mapped_column(Text, nullable=False)
    createdByUuid: Mapped[str] = mapped_column(Text, nullable=False)
    createdAt: Mapped[datetime.datetime] = mapped_column(
        TIMESTAMP(precision=3), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    updatedAt: Mapped[datetime.datetime] = mapped_column(TIMESTAMP(precision=3), nullable=False)
    isAppended: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    validatedAt: Mapped[Optional[datetime.datetime]] = mapped_column(TIMESTAMP(precision=3))


class Idea(Base):
    __tablename__ = "Idea"
    __table_args__ = (
        PrimaryKeyConstraint("id", name="Idea_pkey"),
        Index("Idea_assigneeUuid_idx", "assigneeUuid"),
        Index("Idea_companyUuid_idx", "companyUuid"),
        Index("Idea_parentUuid_idx", "parentUuid"),
        Index("Idea_projectUuid_idx", "projectUuid"),
        Index("Idea_status_idx", "status"),
        Index("Idea_uuid_key", "uuid", unique=True),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    uuid: Mapped[str] = mapped_column(Text, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    createdAt: Mapped[datetime.datetime] = mapped_column(
        TIMESTAMP(precision=3), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    updatedAt: Mapped[datetime.datetime] = mapped_column(TIMESTAMP(precision=3), nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'open'::text"))
    companyUuid: Mapped[str] = mapped_column(Text, nullable=False)
    createdByUuid: Mapped[str] = mapped_column(Text, nullable=False)
    projectUuid: Mapped[str] = mapped_column(Text, nullable=False)
    isContainer: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    content: Mapped[Optional[str]] = mapped_column(Text)
    attachments: Mapped[Optional[object]] = mapped_column(JSONB)
    assignedAt: Mapped[Optional[datetime.datetime]] = mapped_column(TIMESTAMP(precision=3))
    assigneeType: Mapped[Optional[str]] = mapped_column(Text)
    assignedByUuid: Mapped[Optional[str]] = mapped_column(Text)
    assigneeUuid: Mapped[Optional[str]] = mapped_column(Text)
    elaborationDepth: Mapped[Optional[str]] = mapped_column(Text)
    elaborationStatus: Mapped[Optional[str]] = mapped_column(Text)
    parentUuid: Mapped[Optional[str]] = mapped_column(Text)
    cwdSource: Mapped[Optional[str]] = mapped_column(Text)
    cwdHost: Mapped[Optional[str]] = mapped_column(Text)
    runtimeCwd: Mapped[Optional[str]] = mapped_column(Text)
    assignedByType: Mapped[Optional[str]] = mapped_column(Text)


class LocalUserAudit(Base):
    __tablename__ = "LocalUserAudit"
    __table_args__ = (
        PrimaryKeyConstraint("uuid", name="LocalUserAudit_pkey"),
        Index("LocalUserAudit_companyUuid_createdAt_idx", "companyUuid", "createdAt"),
        Index("LocalUserAudit_targetUuid_idx", "targetUuid"),
    )

    uuid: Mapped[str] = mapped_column(Text, primary_key=True)
    companyUuid: Mapped[str] = mapped_column(Text, nullable=False)
    actorType: Mapped[str] = mapped_column(Text, nullable=False)
    actorUuid: Mapped[str] = mapped_column(Text, nullable=False)
    targetUuid: Mapped[str] = mapped_column(Text, nullable=False)
    action: Mapped[str] = mapped_column(Text, nullable=False)
    createdAt: Mapped[datetime.datetime] = mapped_column(
        TIMESTAMP(precision=3), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )


class Mention(Base):
    __tablename__ = "Mention"
    __table_args__ = (
        PrimaryKeyConstraint("id", name="Mention_pkey"),
        Index("Mention_companyUuid_idx", "companyUuid"),
        Index("Mention_mentionedType_mentionedUuid_idx", "mentionedType", "mentionedUuid"),
        Index("Mention_sourceType_sourceUuid_idx", "sourceType", "sourceUuid"),
        Index("Mention_uuid_key", "uuid", unique=True),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    uuid: Mapped[str] = mapped_column(Text, nullable=False)
    companyUuid: Mapped[str] = mapped_column(Text, nullable=False)
    sourceType: Mapped[str] = mapped_column(Text, nullable=False)
    sourceUuid: Mapped[str] = mapped_column(Text, nullable=False)
    mentionedType: Mapped[str] = mapped_column(Text, nullable=False)
    mentionedUuid: Mapped[str] = mapped_column(Text, nullable=False)
    actorType: Mapped[str] = mapped_column(Text, nullable=False)
    actorUuid: Mapped[str] = mapped_column(Text, nullable=False)
    createdAt: Mapped[datetime.datetime] = mapped_column(
        TIMESTAMP(precision=3), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )


class Notification(Base):
    __tablename__ = "Notification"
    __table_args__ = (
        PrimaryKeyConstraint("id", name="Notification_pkey"),
        Index("Notification_companyUuid_recipientUuid_idx", "companyUuid", "recipientUuid"),
        Index("Notification_entityType_entityUuid_idx", "entityType", "entityUuid"),
        Index("Notification_projectUuid_idx", "projectUuid"),
        Index("Notification_recipientType_recipientUuid_readAt_idx", "recipientType", "recipientUuid", "readAt"),
        Index("Notification_uuid_key", "uuid", unique=True),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    uuid: Mapped[str] = mapped_column(Text, nullable=False)
    companyUuid: Mapped[str] = mapped_column(Text, nullable=False)
    projectUuid: Mapped[str] = mapped_column(Text, nullable=False)
    recipientType: Mapped[str] = mapped_column(Text, nullable=False)
    recipientUuid: Mapped[str] = mapped_column(Text, nullable=False)
    entityType: Mapped[str] = mapped_column(Text, nullable=False)
    entityUuid: Mapped[str] = mapped_column(Text, nullable=False)
    entityTitle: Mapped[str] = mapped_column(Text, nullable=False)
    projectName: Mapped[str] = mapped_column(Text, nullable=False)
    action: Mapped[str] = mapped_column(Text, nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    actorType: Mapped[str] = mapped_column(Text, nullable=False)
    actorUuid: Mapped[str] = mapped_column(Text, nullable=False)
    actorName: Mapped[str] = mapped_column(Text, nullable=False)
    createdAt: Mapped[datetime.datetime] = mapped_column(
        TIMESTAMP(precision=3), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    updatedAt: Mapped[datetime.datetime] = mapped_column(TIMESTAMP(precision=3), nullable=False)
    readAt: Mapped[Optional[datetime.datetime]] = mapped_column(TIMESTAMP(precision=3))
    archivedAt: Mapped[Optional[datetime.datetime]] = mapped_column(TIMESTAMP(precision=3))
    instructionText: Mapped[Optional[str]] = mapped_column(Text)


class NotificationPreference(Base):
    __tablename__ = "NotificationPreference"
    __table_args__ = (
        PrimaryKeyConstraint("id", name="NotificationPreference_pkey"),
        Index("NotificationPreference_companyUuid_idx", "companyUuid"),
        Index("NotificationPreference_ownerType_ownerUuid_key", "ownerType", "ownerUuid", unique=True),
        Index("NotificationPreference_uuid_key", "uuid", unique=True),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    uuid: Mapped[str] = mapped_column(Text, nullable=False)
    companyUuid: Mapped[str] = mapped_column(Text, nullable=False)
    ownerType: Mapped[str] = mapped_column(Text, nullable=False)
    ownerUuid: Mapped[str] = mapped_column(Text, nullable=False)
    taskAssigned: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    taskStatusChanged: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    taskVerified: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    taskReopened: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    proposalSubmitted: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    proposalApproved: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    proposalRejected: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    ideaClaimed: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    commentAdded: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    createdAt: Mapped[datetime.datetime] = mapped_column(
        TIMESTAMP(precision=3), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    updatedAt: Mapped[datetime.datetime] = mapped_column(TIMESTAMP(precision=3), nullable=False)
    elaborationAnswered: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    elaborationRequested: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    mentioned: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))


class Project(Base):
    __tablename__ = "Project"
    __table_args__ = (
        PrimaryKeyConstraint("id", name="Project_pkey"),
        Index("Project_companyUuid_idx", "companyUuid"),
        Index("Project_companyUuid_visibility_idx", "companyUuid", "visibility"),
        Index("Project_groupUuid_idx", "groupUuid"),
        Index("Project_uuid_key", "uuid", unique=True),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    uuid: Mapped[str] = mapped_column(Text, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    createdAt: Mapped[datetime.datetime] = mapped_column(
        TIMESTAMP(precision=3), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    updatedAt: Mapped[datetime.datetime] = mapped_column(TIMESTAMP(precision=3), nullable=False)
    companyUuid: Mapped[str] = mapped_column(Text, nullable=False)
    visibility: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'public'::text"))
    description: Mapped[Optional[str]] = mapped_column(Text)
    groupUuid: Mapped[Optional[str]] = mapped_column(Text)
    createdByUuid: Mapped[Optional[str]] = mapped_column(Text)


class ProjectAgentCwdPreference(Base):
    __tablename__ = "ProjectAgentCwdPreference"
    __table_args__ = (
        PrimaryKeyConstraint("id", name="ProjectAgentCwdPreference_pkey"),
        Index("ProjectAgentCwdPreference_agentUuid_idx", "agentUuid"),
        Index("ProjectAgentCwdPreference_anchorAgentInstanceUuid_idx", "anchorAgentInstanceUuid"),
        Index("ProjectAgentCwdPreference_companyUuid_projectUuid_idx", "companyUuid", "projectUuid"),
        Index("ProjectAgentCwdPreference_projectUuid_idx", "projectUuid"),
        Index(
            "ProjectAgentCwdPreference_userUuid_projectUuid_agentUuid_key",
            "userUuid",
            "projectUuid",
            "agentUuid",
            unique=True,
        ),
        Index("ProjectAgentCwdPreference_uuid_key", "uuid", unique=True),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    uuid: Mapped[str] = mapped_column(Text, nullable=False)
    companyUuid: Mapped[str] = mapped_column(Text, nullable=False)
    userUuid: Mapped[str] = mapped_column(Text, nullable=False)
    projectUuid: Mapped[str] = mapped_column(Text, nullable=False)
    agentUuid: Mapped[str] = mapped_column(Text, nullable=False)
    host: Mapped[str] = mapped_column(Text, nullable=False)
    cwd: Mapped[str] = mapped_column(Text, nullable=False)
    createdAt: Mapped[datetime.datetime] = mapped_column(
        TIMESTAMP(precision=3), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    updatedAt: Mapped[datetime.datetime] = mapped_column(TIMESTAMP(precision=3), nullable=False)
    anchorAgentInstanceUuid: Mapped[Optional[str]] = mapped_column(Text)


class ProjectAgentTeam(Base):
    __tablename__ = "ProjectAgentTeam"
    __table_args__ = (
        PrimaryKeyConstraint("uuid", name="ProjectAgentTeam_pkey"),
        Index("ProjectAgentTeam_companyUuid_ownerUuid_idx", "companyUuid", "ownerUuid"),
        Index("ProjectAgentTeam_ownerUuid_idx", "ownerUuid"),
        Index("ProjectAgentTeam_projectUuid_ownerUuid_key", "projectUuid", "ownerUuid", unique=True),
        Index("ProjectAgentTeam_templateUuid_idx", "templateUuid"),
    )

    uuid: Mapped[str] = mapped_column(Text, primary_key=True)
    companyUuid: Mapped[str] = mapped_column(Text, nullable=False)
    projectUuid: Mapped[str] = mapped_column(Text, nullable=False)
    ownerUuid: Mapped[str] = mapped_column(Text, nullable=False)
    templateName: Mapped[str] = mapped_column(Text, nullable=False)
    overrides: Mapped[object] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    snapshot: Mapped[object] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    revision: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("1"))
    createdAt: Mapped[datetime.datetime] = mapped_column(
        TIMESTAMP(precision=3), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    updatedAt: Mapped[datetime.datetime] = mapped_column(TIMESTAMP(precision=3), nullable=False)
    templateUuid: Mapped[Optional[str]] = mapped_column(Text)
    lastLeadAgentUuid: Mapped[Optional[str]] = mapped_column(Text)


class ProjectGroup(Base):
    __tablename__ = "ProjectGroup"
    __table_args__ = (
        CheckConstraint(
            "visibility = ANY (ARRAY['public'::text, 'private'::text])", name="ProjectGroup_visibility_check"
        ),
        PrimaryKeyConstraint("id", name="ProjectGroup_pkey"),
        Index("ProjectGroup_companyUuid_idx", "companyUuid"),
        Index("ProjectGroup_uuid_key", "uuid", unique=True),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    uuid: Mapped[str] = mapped_column(Text, nullable=False)
    companyUuid: Mapped[str] = mapped_column(Text, nullable=False)
    name: Mapped[str] = mapped_column(Text, nullable=False)
    createdAt: Mapped[datetime.datetime] = mapped_column(
        TIMESTAMP(precision=3), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    updatedAt: Mapped[datetime.datetime] = mapped_column(TIMESTAMP(precision=3), nullable=False)
    visibility: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'public'::text"))
    accessVersion: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    description: Mapped[Optional[str]] = mapped_column(Text, server_default=text("''::text"))
    createdByUuid: Mapped[Optional[str]] = mapped_column(Text)


class ProjectGroupMember(Base):
    __tablename__ = "ProjectGroupMember"
    __table_args__ = (
        CheckConstraint(
            "role = ANY (ARRAY['viewer'::text, 'editor'::text, 'admin'::text])", name="ProjectGroupMember_role_check"
        ),
        PrimaryKeyConstraint("id", name="ProjectGroupMember_pkey"),
        Index("ProjectGroupMember_companyUuid_userUuid_idx", "companyUuid", "userUuid"),
        Index("ProjectGroupMember_groupUuid_userUuid_key", "groupUuid", "userUuid", unique=True),
        Index("ProjectGroupMember_uuid_key", "uuid", unique=True),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    uuid: Mapped[str] = mapped_column(Text, nullable=False)
    companyUuid: Mapped[str] = mapped_column(Text, nullable=False)
    groupUuid: Mapped[str] = mapped_column(Text, nullable=False)
    userUuid: Mapped[str] = mapped_column(Text, nullable=False)
    role: Mapped[str] = mapped_column(Text, nullable=False)
    createdAt: Mapped[datetime.datetime] = mapped_column(
        TIMESTAMP(precision=3), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    updatedAt: Mapped[datetime.datetime] = mapped_column(TIMESTAMP(precision=3), nullable=False)
    addedByUuid: Mapped[Optional[str]] = mapped_column(Text)


class ProjectMember(Base):
    __tablename__ = "ProjectMember"
    __table_args__ = (
        PrimaryKeyConstraint("id", name="ProjectMember_pkey"),
        Index("ProjectMember_companyUuid_userUuid_idx", "companyUuid", "userUuid"),
        Index("ProjectMember_projectUuid_userUuid_key", "projectUuid", "userUuid", unique=True),
        Index("ProjectMember_uuid_key", "uuid", unique=True),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    uuid: Mapped[str] = mapped_column(Text, nullable=False)
    companyUuid: Mapped[str] = mapped_column(Text, nullable=False)
    projectUuid: Mapped[str] = mapped_column(Text, nullable=False)
    userUuid: Mapped[str] = mapped_column(Text, nullable=False)
    role: Mapped[str] = mapped_column(Text, nullable=False)
    createdAt: Mapped[datetime.datetime] = mapped_column(
        TIMESTAMP(precision=3), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    updatedAt: Mapped[datetime.datetime] = mapped_column(TIMESTAMP(precision=3), nullable=False)
    addedByUuid: Mapped[Optional[str]] = mapped_column(Text)


class ProjectVisit(Base):
    __tablename__ = "ProjectVisit"
    __table_args__ = (
        PrimaryKeyConstraint("id", name="ProjectVisit_pkey"),
        Index("ProjectVisit_companyUuid_idx", "companyUuid"),
        Index("ProjectVisit_userUuid_lastVisitedAt_idx", "userUuid", "lastVisitedAt"),
        Index("ProjectVisit_userUuid_pinnedAt_idx", "userUuid", "pinnedAt"),
        Index("ProjectVisit_userUuid_projectUuid_key", "userUuid", "projectUuid", unique=True),
        Index("ProjectVisit_uuid_key", "uuid", unique=True),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    uuid: Mapped[str] = mapped_column(Text, nullable=False)
    companyUuid: Mapped[str] = mapped_column(Text, nullable=False)
    userUuid: Mapped[str] = mapped_column(Text, nullable=False)
    projectUuid: Mapped[str] = mapped_column(Text, nullable=False)
    lastVisitedAt: Mapped[datetime.datetime] = mapped_column(
        TIMESTAMP(precision=3), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    createdAt: Mapped[datetime.datetime] = mapped_column(
        TIMESTAMP(precision=3), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    updatedAt: Mapped[datetime.datetime] = mapped_column(TIMESTAMP(precision=3), nullable=False)
    pinnedAt: Mapped[Optional[datetime.datetime]] = mapped_column(TIMESTAMP(precision=3))


class Proposal(Base):
    __tablename__ = "Proposal"
    __table_args__ = (
        PrimaryKeyConstraint("id", name="Proposal_pkey"),
        Index("Proposal_companyUuid_idx", "companyUuid"),
        Index("Proposal_projectUuid_idx", "projectUuid"),
        Index("Proposal_status_idx", "status"),
        Index("Proposal_uuid_key", "uuid", unique=True),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    uuid: Mapped[str] = mapped_column(Text, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    inputType: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'draft'::text"))
    createdAt: Mapped[datetime.datetime] = mapped_column(
        TIMESTAMP(precision=3), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    updatedAt: Mapped[datetime.datetime] = mapped_column(TIMESTAMP(precision=3), nullable=False)
    companyUuid: Mapped[str] = mapped_column(Text, nullable=False)
    createdByUuid: Mapped[str] = mapped_column(Text, nullable=False)
    inputUuids: Mapped[object] = mapped_column(JSONB, nullable=False)
    projectUuid: Mapped[str] = mapped_column(Text, nullable=False)
    createdByType: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'agent'::text"))
    description: Mapped[Optional[str]] = mapped_column(Text)
    reviewNote: Mapped[Optional[str]] = mapped_column(Text)
    reviewedAt: Mapped[Optional[datetime.datetime]] = mapped_column(TIMESTAMP(precision=3))
    reviewedByUuid: Mapped[Optional[str]] = mapped_column(Text)
    documentDrafts: Mapped[Optional[object]] = mapped_column(JSONB)
    taskDrafts: Mapped[Optional[object]] = mapped_column(JSONB)


class ReferenceArtifact(Base):
    __tablename__ = "ReferenceArtifact"
    __table_args__ = (
        PrimaryKeyConstraint("id", name="ReferenceArtifact_pkey"),
        Index("ReferenceArtifact_companyUuid_idx", "companyUuid"),
        Index("ReferenceArtifact_targetType_targetUuid_idx", "targetType", "targetUuid"),
        Index("ReferenceArtifact_uuid_key", "uuid", unique=True),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    uuid: Mapped[str] = mapped_column(Text, nullable=False)
    companyUuid: Mapped[str] = mapped_column(Text, nullable=False)
    targetType: Mapped[str] = mapped_column(Text, nullable=False)
    targetUuid: Mapped[str] = mapped_column(Text, nullable=False)
    type: Mapped[str] = mapped_column(Text, nullable=False)
    url: Mapped[str] = mapped_column(Text, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    createdByType: Mapped[str] = mapped_column(Text, nullable=False)
    createdByUuid: Mapped[str] = mapped_column(Text, nullable=False)
    createdAt: Mapped[datetime.datetime] = mapped_column(
        TIMESTAMP(precision=3), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    updatedAt: Mapped[datetime.datetime] = mapped_column(TIMESTAMP(precision=3), nullable=False)
    notes: Mapped[Optional[str]] = mapped_column(Text)


class SessionTaskCheckin(Base):
    __tablename__ = "SessionTaskCheckin"
    __table_args__ = (
        PrimaryKeyConstraint("id", name="SessionTaskCheckin_pkey"),
        Index("SessionTaskCheckin_sessionUuid_idx", "sessionUuid"),
        Index("SessionTaskCheckin_sessionUuid_taskUuid_key", "sessionUuid", "taskUuid", unique=True),
        Index("SessionTaskCheckin_taskUuid_idx", "taskUuid"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    sessionUuid: Mapped[str] = mapped_column(Text, nullable=False)
    taskUuid: Mapped[str] = mapped_column(Text, nullable=False)
    checkinAt: Mapped[datetime.datetime] = mapped_column(
        TIMESTAMP(precision=3), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    checkoutAt: Mapped[Optional[datetime.datetime]] = mapped_column(TIMESTAMP(precision=3))


class Task(Base):
    __tablename__ = "Task"
    __table_args__ = (
        PrimaryKeyConstraint("id", name="Task_pkey"),
        Index("Task_assigneeUuid_idx", "assigneeUuid"),
        Index("Task_companyUuid_idx", "companyUuid"),
        Index("Task_ideaUuid_idx", "ideaUuid"),
        Index("Task_projectUuid_idx", "projectUuid"),
        Index("Task_proposalUuid_idx", "proposalUuid"),
        Index("Task_status_idx", "status"),
        Index("Task_uuid_key", "uuid", unique=True),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    uuid: Mapped[str] = mapped_column(Text, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'open'::text"))
    priority: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'medium'::text"))
    createdAt: Mapped[datetime.datetime] = mapped_column(
        TIMESTAMP(precision=3), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    updatedAt: Mapped[datetime.datetime] = mapped_column(TIMESTAMP(precision=3), nullable=False)
    companyUuid: Mapped[str] = mapped_column(Text, nullable=False)
    createdByUuid: Mapped[str] = mapped_column(Text, nullable=False)
    projectUuid: Mapped[str] = mapped_column(Text, nullable=False)
    description: Mapped[Optional[str]] = mapped_column(Text)
    assigneeType: Mapped[Optional[str]] = mapped_column(Text)
    assignedAt: Mapped[Optional[datetime.datetime]] = mapped_column(TIMESTAMP(precision=3))
    assignedByUuid: Mapped[Optional[str]] = mapped_column(Text)
    assigneeUuid: Mapped[Optional[str]] = mapped_column(Text)
    proposalUuid: Mapped[Optional[str]] = mapped_column(Text)
    storyPoints: Mapped[Optional[float]] = mapped_column(Double(53))
    acceptanceCriteria: Mapped[Optional[str]] = mapped_column(Text)
    cwdSource: Mapped[Optional[str]] = mapped_column(Text)
    cwdHost: Mapped[Optional[str]] = mapped_column(Text)
    runtimeCwd: Mapped[Optional[str]] = mapped_column(Text)
    assignedByType: Mapped[Optional[str]] = mapped_column(Text)
    ideaUuid: Mapped[Optional[str]] = mapped_column(Text)


class TaskDependency(Base):
    __tablename__ = "TaskDependency"
    __table_args__ = (
        PrimaryKeyConstraint("id", name="TaskDependency_pkey"),
        Index("TaskDependency_dependsOnUuid_idx", "dependsOnUuid"),
        Index("TaskDependency_taskUuid_dependsOnUuid_key", "taskUuid", "dependsOnUuid", unique=True),
        Index("TaskDependency_taskUuid_idx", "taskUuid"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    taskUuid: Mapped[str] = mapped_column(Text, nullable=False)
    dependsOnUuid: Mapped[str] = mapped_column(Text, nullable=False)
    createdAt: Mapped[datetime.datetime] = mapped_column(
        TIMESTAMP(precision=3), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )


class User(Base):
    __tablename__ = "User"
    __table_args__ = (
        PrimaryKeyConstraint("id", name="User_pkey"),
        Index("User_companyUuid_idx", "companyUuid"),
        Index("User_companyUuid_localEmail_key", "companyUuid", "localEmail", unique=True),
        Index("User_companyUuid_oidcSub_key", "companyUuid", "oidcSub", unique=True),
        Index("User_companyUuid_username_key", "companyUuid", "username", unique=True),
        Index("User_uuid_key", "uuid", unique=True),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    uuid: Mapped[str] = mapped_column(Text, nullable=False)
    oidcSub: Mapped[str] = mapped_column(Text, nullable=False)
    createdAt: Mapped[datetime.datetime] = mapped_column(
        TIMESTAMP(precision=3), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    companyUuid: Mapped[str] = mapped_column(Text, nullable=False)
    authType: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'oidc'::text"))
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'active'::text"))
    workspaceAdmin: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    sessionVersion: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    avatarSeed: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("(gen_random_uuid())::text"))
    nameCustomized: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    email: Mapped[Optional[str]] = mapped_column(Text)
    name: Mapped[Optional[str]] = mapped_column(Text)
    avatarUrl: Mapped[Optional[str]] = mapped_column(Text)
    username: Mapped[Optional[str]] = mapped_column(Text)
    localEmail: Mapped[Optional[str]] = mapped_column(Text)
    passwordHash: Mapped[Optional[str]] = mapped_column(Text)
    deletedAt: Mapped[Optional[datetime.datetime]] = mapped_column(TIMESTAMP(precision=3))


class UserCredentialToken(Base):
    __tablename__ = "UserCredentialToken"
    __table_args__ = (
        PrimaryKeyConstraint("uuid", name="UserCredentialToken_pkey"),
        Index("UserCredentialToken_companyUuid_idx", "companyUuid"),
        Index("UserCredentialToken_tokenHash_key", "tokenHash", unique=True),
        Index("UserCredentialToken_userUuid_idx", "userUuid"),
    )

    uuid: Mapped[str] = mapped_column(Text, primary_key=True)
    companyUuid: Mapped[str] = mapped_column(Text, nullable=False)
    userUuid: Mapped[str] = mapped_column(Text, nullable=False)
    tokenHash: Mapped[str] = mapped_column(Text, nullable=False)
    purpose: Mapped[str] = mapped_column(Text, nullable=False)
    sessionVersion: Mapped[int] = mapped_column(Integer, nullable=False)
    expiresAt: Mapped[datetime.datetime] = mapped_column(TIMESTAMP(precision=3), nullable=False)
    createdAt: Mapped[datetime.datetime] = mapped_column(
        TIMESTAMP(precision=3), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    usedAt: Mapped[Optional[datetime.datetime]] = mapped_column(TIMESTAMP(precision=3))


# ---- connectors (migration 0002): two-way task sync with external trackers --------------------------------------
class IntegrationConnection(Base):
    __tablename__ = "IntegrationConnection"
    __table_args__ = (
        PrimaryKeyConstraint("id", name="IntegrationConnection_pkey"),
        Index("IntegrationConnection_companyUuid_idx", "companyUuid"),
        Index("IntegrationConnection_uuid_key", "uuid", unique=True),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    uuid: Mapped[str] = mapped_column(Text, nullable=False)
    companyUuid: Mapped[str] = mapped_column(Text, nullable=False)
    provider: Mapped[str] = mapped_column(Text, nullable=False)  # linear | jira | asana | monday
    displayName: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'active'::text"))
    authType: Mapped[str] = mapped_column(Text, nullable=False)  # oauth | token
    credentialsEnc: Mapped[str] = mapped_column(Text, nullable=False)  # versioned AES-GCM envelope, never plaintext
    config: Mapped[object] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    createdByUuid: Mapped[str] = mapped_column(Text, nullable=False)
    createdAt: Mapped[datetime.datetime] = mapped_column(
        TIMESTAMP(precision=3), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    updatedAt: Mapped[datetime.datetime] = mapped_column(TIMESTAMP(precision=3), nullable=False)
    webhookSecretEnc: Mapped[Optional[str]] = mapped_column(Text)
    lastSyncAt: Mapped[Optional[datetime.datetime]] = mapped_column(TIMESTAMP(precision=3))
    lastError: Mapped[Optional[str]] = mapped_column(Text)


class IntegrationProjectLink(Base):
    __tablename__ = "IntegrationProjectLink"
    __table_args__ = (
        PrimaryKeyConstraint("id", name="IntegrationProjectLink_pkey"),
        Index("IntegrationProjectLink_companyUuid_idx", "companyUuid"),
        Index("IntegrationProjectLink_connectionUuid_projectUuid_key", "connectionUuid", "projectUuid", unique=True),
        Index("IntegrationProjectLink_projectUuid_idx", "projectUuid"),
        Index("IntegrationProjectLink_uuid_key", "uuid", unique=True),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    uuid: Mapped[str] = mapped_column(Text, nullable=False)
    companyUuid: Mapped[str] = mapped_column(Text, nullable=False)
    connectionUuid: Mapped[str] = mapped_column(Text, nullable=False)
    projectUuid: Mapped[str] = mapped_column(Text, nullable=False)
    externalContainerId: Mapped[str] = mapped_column(Text, nullable=False)
    externalContainerName: Mapped[str] = mapped_column(Text, nullable=False)
    statusMapping: Mapped[object] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    pushEnabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    pullEnabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    syncComments: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    importNew: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("true"))
    createdAt: Mapped[datetime.datetime] = mapped_column(
        TIMESTAMP(precision=3), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    updatedAt: Mapped[datetime.datetime] = mapped_column(TIMESTAMP(precision=3), nullable=False)
    externalWebhookId: Mapped[Optional[str]] = mapped_column(Text)
    cursor: Mapped[Optional[str]] = mapped_column(Text)
    lastPolledAt: Mapped[Optional[datetime.datetime]] = mapped_column(TIMESTAMP(precision=3))


class ExternalLink(Base):
    __tablename__ = "ExternalLink"
    __table_args__ = (
        PrimaryKeyConstraint("id", name="ExternalLink_pkey"),
        Index("ExternalLink_companyUuid_idx", "companyUuid"),
        Index("ExternalLink_connectionUuid_entityUuid_key", "connectionUuid", "entityUuid", unique=True),
        Index("ExternalLink_connectionUuid_externalId_key", "connectionUuid", "externalId", unique=True),
        Index("ExternalLink_entityUuid_idx", "entityUuid"),
        Index("ExternalLink_uuid_key", "uuid", unique=True),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    uuid: Mapped[str] = mapped_column(Text, nullable=False)
    companyUuid: Mapped[str] = mapped_column(Text, nullable=False)
    connectionUuid: Mapped[str] = mapped_column(Text, nullable=False)
    entityType: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'task'::text"))
    entityUuid: Mapped[str] = mapped_column(Text, nullable=False)
    externalId: Mapped[str] = mapped_column(Text, nullable=False)
    createdAt: Mapped[datetime.datetime] = mapped_column(
        TIMESTAMP(precision=3), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    updatedAt: Mapped[datetime.datetime] = mapped_column(TIMESTAMP(precision=3), nullable=False)
    externalKey: Mapped[Optional[str]] = mapped_column(Text)
    externalUrl: Mapped[Optional[str]] = mapped_column(Text)
    lastPushedHash: Mapped[Optional[str]] = mapped_column(Text)
    lastExternalUpdatedAt: Mapped[Optional[datetime.datetime]] = mapped_column(TIMESTAMP(precision=3))


class IntegrationOutbox(Base):
    __tablename__ = "IntegrationOutbox"
    __table_args__ = (
        PrimaryKeyConstraint("id", name="IntegrationOutbox_pkey"),
        Index("IntegrationOutbox_companyUuid_idx", "companyUuid"),
        Index("IntegrationOutbox_connectionUuid_idx", "connectionUuid"),
        Index("IntegrationOutbox_status_nextAttemptAt_idx", "status", "nextAttemptAt"),
        Index("IntegrationOutbox_uuid_key", "uuid", unique=True),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    uuid: Mapped[str] = mapped_column(Text, nullable=False)
    companyUuid: Mapped[str] = mapped_column(Text, nullable=False)
    connectionUuid: Mapped[str] = mapped_column(Text, nullable=False)
    entityType: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'task'::text"))
    entityUuid: Mapped[str] = mapped_column(Text, nullable=False)
    op: Mapped[str] = mapped_column(Text, nullable=False)  # create | update | comment
    payload: Mapped[object] = mapped_column(JSONB, nullable=False, server_default=text("'{}'::jsonb"))
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    nextAttemptAt: Mapped[datetime.datetime] = mapped_column(
        TIMESTAMP(precision=3), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    status: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'pending'::text"))
    createdAt: Mapped[datetime.datetime] = mapped_column(
        TIMESTAMP(precision=3), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    lastError: Mapped[Optional[str]] = mapped_column(Text)


class IntegrationInbound(Base):
    __tablename__ = "IntegrationInbound"
    __table_args__ = (
        PrimaryKeyConstraint("id", name="IntegrationInbound_pkey"),
        Index("IntegrationInbound_companyUuid_idx", "companyUuid"),
        Index("IntegrationInbound_connectionUuid_deliveryId_key", "connectionUuid", "deliveryId", unique=True),
        Index("IntegrationInbound_receivedAt_idx", "receivedAt"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    companyUuid: Mapped[str] = mapped_column(Text, nullable=False)
    connectionUuid: Mapped[str] = mapped_column(Text, nullable=False)
    deliveryId: Mapped[str] = mapped_column(Text, nullable=False)
    receivedAt: Mapped[datetime.datetime] = mapped_column(
        TIMESTAMP(precision=3), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )


# ---- GitHub pull-request links (migrations 0003, 0004) -------------------------------------------------------------------
class TaskPullRequest(Base):
    __tablename__ = "TaskPullRequest"
    __table_args__ = (
        PrimaryKeyConstraint("id", name="TaskPullRequest_pkey"),
        Index("TaskPullRequest_companyUuid_idx", "companyUuid"),
        Index("TaskPullRequest_companyUuid_repo_number_idx", "companyUuid", "repo", "number"),
        Index("TaskPullRequest_taskUuid_repo_number_key", "taskUuid", "repo", "number", unique=True),
        Index("TaskPullRequest_uuid_key", "uuid", unique=True),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    uuid: Mapped[str] = mapped_column(Text, nullable=False)
    companyUuid: Mapped[str] = mapped_column(Text, nullable=False)
    taskUuid: Mapped[str] = mapped_column(Text, nullable=False)
    connectionUuid: Mapped[str] = mapped_column(Text, nullable=False)
    repo: Mapped[str] = mapped_column(Text, nullable=False)  # "owner/name"
    number: Mapped[int] = mapped_column(Integer, nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    state: Mapped[str] = mapped_column(Text, nullable=False)  # open | closed
    merged: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    draft: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("false"))
    checks: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("'none'::text"))
    reviews: Mapped[str] = mapped_column(
        Text, nullable=False, server_default=text("'none'::text")
    )  # none | approved | changes_requested
    url: Mapped[str] = mapped_column(Text, nullable=False)
    headBranch: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''::text"))
    headSha: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''::text"))
    authorLogin: Mapped[str] = mapped_column(Text, nullable=False, server_default=text("''::text"))
    createdAt: Mapped[datetime.datetime] = mapped_column(
        TIMESTAMP(precision=3), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    updatedAt: Mapped[datetime.datetime] = mapped_column(TIMESTAMP(precision=3), nullable=False)
