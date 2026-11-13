"""approvals action key.

Revision ID: ee9e1df76839
Revises: eb057affe764
Create Date: 2026-11-13 13:48:55.571834

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "ee9e1df76839"
down_revision: str | Sequence[str] | None = "eb057affe764"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Rename interrupt_id to action_key (pause ID + tool call ID), keeping existing rows."""
    op.drop_constraint(op.f("uq_approvals_interrupt_id"), "approvals", type_="unique")
    op.alter_column(
        "approvals",
        "interrupt_id",
        new_column_name="action_key",
        type_=sa.String(length=200),
        existing_type=sa.String(length=100),
        existing_nullable=False,
    )
    op.create_unique_constraint(op.f("uq_approvals_action_key"), "approvals", ["action_key"])


def downgrade() -> None:
    """Rename action_key back to interrupt_id."""
    op.drop_constraint(op.f("uq_approvals_action_key"), "approvals", type_="unique")
    op.alter_column(
        "approvals",
        "action_key",
        new_column_name="interrupt_id",
        type_=sa.String(length=100),
        existing_type=sa.String(length=200),
        existing_nullable=False,
    )
    op.create_unique_constraint(op.f("uq_approvals_interrupt_id"), "approvals", ["interrupt_id"])
