"""goals.

A goal is a schedule Grove keeps working on: it needs notes between runs and an optional end.

Revision ID: a3f7d1c9e520
Revises: 5e2c8a7d4b16
Create Date: 2026-12-25 15:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a3f7d1c9e520"
down_revision: str | Sequence[str] | None = "5e2c8a7d4b16"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add schedules.notes and schedules.ends_at; existing schedules leave them empty."""
    op.add_column("schedules", sa.Column("notes", sa.Text(), nullable=True))
    op.add_column("schedules", sa.Column("ends_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    """Remove the goal columns."""
    op.drop_column("schedules", "ends_at")
    op.drop_column("schedules", "notes")
