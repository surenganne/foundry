"""GitHub pull-request links: TaskPullRequest (no foreign keys, like every other table).

Revision ID: 0003
Revises: 0002
"""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None

_TS = postgresql.TIMESTAMP(precision=3)


def _txt(name: str, default: str | None = None) -> sa.Column[str]:
    return sa.Column(name, sa.Text(), nullable=False, server_default=sa.text(default) if default else None)


def _bool(name: str) -> sa.Column[bool]:
    return sa.Column(name, sa.Boolean(), nullable=False, server_default=sa.text("false"))


def upgrade() -> None:
    op.create_table(
        "TaskPullRequest",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        _txt("uuid"), _txt("companyUuid"), _txt("taskUuid"), _txt("connectionUuid"), _txt("repo"),
        sa.Column("number", sa.Integer(), nullable=False),
        _txt("title"), _txt("state"), _bool("merged"), _bool("draft"), _txt("checks", "'none'::text"), _txt("url"),
        _txt("headBranch", "''::text"), _txt("headSha", "''::text"), _txt("authorLogin", "''::text"),
        sa.Column("createdAt", _TS, nullable=False, server_default=sa.text("CURRENT_TIMESTAMP")),
        sa.Column("updatedAt", _TS, nullable=False),
        sa.PrimaryKeyConstraint("id", name="TaskPullRequest_pkey"),
    )  # fmt: skip
    op.create_index("TaskPullRequest_companyUuid_idx", "TaskPullRequest", ["companyUuid"])
    op.create_index("TaskPullRequest_companyUuid_repo_number_idx", "TaskPullRequest", ["companyUuid", "repo", "number"])
    op.create_index(
        "TaskPullRequest_taskUuid_repo_number_key", "TaskPullRequest", ["taskUuid", "repo", "number"], unique=True
    )
    op.create_index("TaskPullRequest_uuid_key", "TaskPullRequest", ["uuid"], unique=True)


def downgrade() -> None:
    op.drop_table("TaskPullRequest")
