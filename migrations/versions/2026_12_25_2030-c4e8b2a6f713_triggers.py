"""triggers.

A trigger is a schedule without a clock time: it watches an app and fires when something changes.

Revision ID: c4e8b2a6f713
Revises: a3f7d1c9e520
Create Date: 2026-12-25 20:30:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "c4e8b2a6f713"
down_revision: str | Sequence[str] | None = "a3f7d1c9e520"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add what a trigger watches and last saw, and which trigger a nudge came from."""
    op.add_column("schedules", sa.Column("app", sa.String(length=50), nullable=True))
    op.add_column("schedules", sa.Column("target", sa.String(length=200), nullable=True))
    op.add_column("schedules", sa.Column("checked_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("schedules", sa.Column("seen", postgresql.JSONB(), nullable=True))
    op.add_column("nudges", sa.Column("schedule_id", sa.BigInteger(), nullable=True))
    op.create_foreign_key(
        op.f("fk_nudges_schedule_id_schedules"),
        "nudges",
        "schedules",
        ["schedule_id"],
        ["id"],
        ondelete="CASCADE",
    )


def downgrade() -> None:
    """Remove the trigger columns."""
    op.drop_constraint(op.f("fk_nudges_schedule_id_schedules"), "nudges", type_="foreignkey")
    op.drop_column("nudges", "schedule_id")
    op.drop_column("schedules", "seen")
    op.drop_column("schedules", "checked_at")
    op.drop_column("schedules", "target")
    op.drop_column("schedules", "app")
