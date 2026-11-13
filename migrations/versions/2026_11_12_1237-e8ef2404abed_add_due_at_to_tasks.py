"""add due_at to tasks.

Revision ID: e8ef2404abed
Revises: d05facc878c1
Create Date: 2026-11-12 12:37:32.422891

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "e8ef2404abed"
down_revision: str | Sequence[str] | None = "d05facc878c1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column("tasks", sa.Column("due_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column("tasks", "due_at")
