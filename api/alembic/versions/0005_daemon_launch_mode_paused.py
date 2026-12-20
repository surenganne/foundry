"""Daemon status visibility: DaemonConnection.launchMode (foreground | background | service) and .paused.

Revision ID: 0005
Revises: 0004
"""

import sqlalchemy as sa

from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("DaemonConnection", sa.Column("launchMode", sa.Text(), nullable=True))
    op.add_column(
        "DaemonConnection", sa.Column("paused", sa.Boolean(), nullable=False, server_default=sa.text("false"))
    )


def downgrade() -> None:
    op.drop_column("DaemonConnection", "paused")
    op.drop_column("DaemonConnection", "launchMode")
