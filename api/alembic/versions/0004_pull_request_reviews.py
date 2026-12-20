"""Review verdict on linked pull requests: TaskPullRequest.reviews (none | approved | changes_requested).

Revision ID: 0004
Revises: 0003
"""

import sqlalchemy as sa

from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "TaskPullRequest", sa.Column("reviews", sa.Text(), nullable=False, server_default=sa.text("'none'::text"))
    )


def downgrade() -> None:
    op.drop_column("TaskPullRequest", "reviews")
