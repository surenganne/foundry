"""Connectors: external trackers (Linear, Jira, Asana, monday.com) synced with tasks. Five tables, no foreign keys.

Revision ID: 0002
Revises: 0001
"""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

_NOW = sa.text("CURRENT_TIMESTAMP")
_TS = postgresql.TIMESTAMP(precision=3)


def _id() -> sa.Column[int]:
    return sa.Column("id", sa.Integer(), autoincrement=True, nullable=False)


def _txt(name: str, nullable: bool = False, default: str | None = None) -> sa.Column[str]:
    return sa.Column(name, sa.Text(), nullable=nullable, server_default=sa.text(default) if default else None)


def _bool(name: str, default: str) -> sa.Column[bool]:
    return sa.Column(name, sa.Boolean(), nullable=False, server_default=sa.text(default))


def _created() -> sa.Column[object]:
    return sa.Column("createdAt", _TS, nullable=False, server_default=_NOW)


def _updated() -> sa.Column[object]:
    return sa.Column("updatedAt", _TS, nullable=False)


def _json(name: str) -> sa.Column[object]:
    return sa.Column(name, postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb"))


def upgrade() -> None:
    op.create_table(
        "IntegrationConnection",
        _id(), _txt("uuid"), _txt("companyUuid"), _txt("provider"), _txt("displayName"),
        _txt("status", default="'active'::text"), _txt("authType"), _txt("credentialsEnc"), _json("config"),
        _txt("createdByUuid"), _created(), _updated(), _txt("webhookSecretEnc", True),
        sa.Column("lastSyncAt", _TS), _txt("lastError", True),
        sa.PrimaryKeyConstraint("id", name="IntegrationConnection_pkey"),
    )  # fmt: skip
    op.create_index("IntegrationConnection_companyUuid_idx", "IntegrationConnection", ["companyUuid"])
    op.create_index("IntegrationConnection_uuid_key", "IntegrationConnection", ["uuid"], unique=True)

    op.create_table(
        "IntegrationProjectLink",
        _id(), _txt("uuid"), _txt("companyUuid"), _txt("connectionUuid"), _txt("projectUuid"),
        _txt("externalContainerId"), _txt("externalContainerName"), _json("statusMapping"),
        _bool("pushEnabled", "true"), _bool("pullEnabled", "true"), _bool("syncComments", "false"),
        _bool("importNew", "false"), _bool("enabled", "true"), _created(), _updated(),
        _txt("externalWebhookId", True), _txt("cursor", True), sa.Column("lastPolledAt", _TS),
        sa.PrimaryKeyConstraint("id", name="IntegrationProjectLink_pkey"),
    )  # fmt: skip
    op.create_index("IntegrationProjectLink_companyUuid_idx", "IntegrationProjectLink", ["companyUuid"])
    op.create_index(
        "IntegrationProjectLink_connectionUuid_projectUuid_key",
        "IntegrationProjectLink",
        ["connectionUuid", "projectUuid"],
        unique=True,
    )
    op.create_index("IntegrationProjectLink_projectUuid_idx", "IntegrationProjectLink", ["projectUuid"])
    op.create_index("IntegrationProjectLink_uuid_key", "IntegrationProjectLink", ["uuid"], unique=True)

    op.create_table(
        "ExternalLink",
        _id(), _txt("uuid"), _txt("companyUuid"), _txt("connectionUuid"),
        _txt("entityType", default="'task'::text"), _txt("entityUuid"), _txt("externalId"), _created(), _updated(),
        _txt("externalKey", True), _txt("externalUrl", True), _txt("lastPushedHash", True),
        sa.Column("lastExternalUpdatedAt", _TS),
        sa.PrimaryKeyConstraint("id", name="ExternalLink_pkey"),
    )  # fmt: skip
    op.create_index("ExternalLink_companyUuid_idx", "ExternalLink", ["companyUuid"])
    op.create_index(
        "ExternalLink_connectionUuid_entityUuid_key", "ExternalLink", ["connectionUuid", "entityUuid"], unique=True
    )
    op.create_index(
        "ExternalLink_connectionUuid_externalId_key", "ExternalLink", ["connectionUuid", "externalId"], unique=True
    )
    op.create_index("ExternalLink_entityUuid_idx", "ExternalLink", ["entityUuid"])
    op.create_index("ExternalLink_uuid_key", "ExternalLink", ["uuid"], unique=True)

    op.create_table(
        "IntegrationOutbox",
        _id(), _txt("uuid"), _txt("companyUuid"), _txt("connectionUuid"),
        _txt("entityType", default="'task'::text"), _txt("entityUuid"), _txt("op"), _json("payload"),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("nextAttemptAt", _TS, nullable=False, server_default=_NOW),
        _txt("status", default="'pending'::text"), _created(), _txt("lastError", True),
        sa.PrimaryKeyConstraint("id", name="IntegrationOutbox_pkey"),
    )  # fmt: skip
    op.create_index("IntegrationOutbox_companyUuid_idx", "IntegrationOutbox", ["companyUuid"])
    op.create_index("IntegrationOutbox_connectionUuid_idx", "IntegrationOutbox", ["connectionUuid"])
    op.create_index("IntegrationOutbox_status_nextAttemptAt_idx", "IntegrationOutbox", ["status", "nextAttemptAt"])
    op.create_index("IntegrationOutbox_uuid_key", "IntegrationOutbox", ["uuid"], unique=True)

    op.create_table(
        "IntegrationInbound",
        _id(), _txt("companyUuid"), _txt("connectionUuid"), _txt("deliveryId"),
        sa.Column("receivedAt", _TS, nullable=False, server_default=_NOW),
        sa.PrimaryKeyConstraint("id", name="IntegrationInbound_pkey"),
    )  # fmt: skip
    op.create_index("IntegrationInbound_companyUuid_idx", "IntegrationInbound", ["companyUuid"])
    op.create_index(
        "IntegrationInbound_connectionUuid_deliveryId_key",
        "IntegrationInbound",
        ["connectionUuid", "deliveryId"],
        unique=True,
    )
    op.create_index("IntegrationInbound_receivedAt_idx", "IntegrationInbound", ["receivedAt"])


def downgrade() -> None:
    for table in (
        "IntegrationInbound",
        "IntegrationOutbox",
        "ExternalLink",
        "IntegrationProjectLink",
        "IntegrationConnection",
    ):
        op.drop_table(table)
