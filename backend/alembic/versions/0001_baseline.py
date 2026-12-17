"""Baseline: the Prisma-migrated schema as of 2026-12-14 (38 tables, 146 indexes, no foreign keys).

A database that Prisma already migrated must be adopted with `alembic stamp 0001` (never upgraded), because the
tables exist. A brand-new database gets them from baseline_schema.sql.

Revision ID: 0001
Revises:
"""

from pathlib import Path

from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None

_SQL = Path(__file__).resolve().parent.parent / "baseline_schema.sql"


def _statements(sql: str) -> list[str]:
    # pg_dump output without functions: no dollar-quoting, so splitting on ";" at end of line is safe.
    assert "$$" not in sql, "baseline contains dollar-quoted bodies; use a real splitter"
    out, buf = [], []
    for line in sql.splitlines():
        if not line.strip() or line.startswith("--"):
            continue
        buf.append(line)
        if line.rstrip().endswith(";"):
            out.append("\n".join(buf))
            buf = []
    assert not buf, "unterminated statement in baseline"
    return out


def upgrade() -> None:
    for stmt in _statements(_SQL.read_text()):
        op.execute(stmt)


def downgrade() -> None:
    raise NotImplementedError("The baseline is not reversible; restore from backup.")
