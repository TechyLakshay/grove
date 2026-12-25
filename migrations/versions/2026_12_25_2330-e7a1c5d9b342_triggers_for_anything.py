"""triggers for anything.

Triggers can watch web pages, any connected app, files and webhooks, and do something.

Revision ID: e7a1c5d9b342
Revises: c4e8b2a6f713
Create Date: 2026-12-25 23:30:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "e7a1c5d9b342"
down_revision: str | Sequence[str] | None = "c4e8b2a6f713"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add what a trigger does, its webhook address, and the events sent to it."""
    op.alter_column("schedules", "target", type_=sa.String(length=2000))
    op.add_column("schedules", sa.Column("arguments", postgresql.JSONB(), nullable=True))
    op.add_column("schedules", sa.Column("then_do", sa.String(length=1000), nullable=True))
    op.add_column("schedules", sa.Column("hook_token", sa.String(length=64), nullable=True))
    op.create_unique_constraint(op.f("uq_schedules_hook_token"), "schedules", ["hook_token"])
    op.create_table(
        "hook_events",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("schedule_id", sa.BigInteger(), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["schedule_id"],
            ["schedules.id"],
            name=op.f("fk_hook_events_schedule_id_schedules"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_hook_events")),
    )
    op.create_index(op.f("ix_hook_events_schedule_id"), "hook_events", ["schedule_id"])


def downgrade() -> None:
    """Remove them; long page addresses are cut to fit the old column."""
    op.drop_table("hook_events")
    op.drop_constraint(op.f("uq_schedules_hook_token"), "schedules", type_="unique")
    op.drop_column("schedules", "hook_token")
    op.drop_column("schedules", "then_do")
    op.drop_column("schedules", "arguments")
    op.alter_column(
        "schedules",
        "target",
        type_=sa.String(length=200),
        postgresql_using="left(target, 200)",
    )
