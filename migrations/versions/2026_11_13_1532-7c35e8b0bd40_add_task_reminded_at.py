"""add task reminded_at.

Revision ID: 7c35e8b0bd40
Revises: ee9e1df76839
Create Date: 2026-11-13 15:32:40.092385

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "7c35e8b0bd40"
down_revision: str | Sequence[str] | None = "ee9e1df76839"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column("tasks", sa.Column("reminded_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column("tasks", "reminded_at")
