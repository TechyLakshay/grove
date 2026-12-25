"""approved trigger actions.

The exact action the owner let a trigger do by itself.

Revision ID: c4e9a7b2d815
Revises: b5d8f3a1c760
Create Date: 2026-12-26 00:10:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "c4e9a7b2d815"
down_revision: str | Sequence[str] | None = "b5d8f3a1c760"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add the approved action to schedules."""
    op.add_column(
        "schedules",
        sa.Column("approved_action", postgresql.JSONB(none_as_null=True), nullable=True),
    )


def downgrade() -> None:
    """Remove the approved action."""
    op.drop_column("schedules", "approved_action")
