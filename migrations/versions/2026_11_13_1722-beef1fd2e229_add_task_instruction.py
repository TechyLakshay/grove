"""add task instruction.

Revision ID: beef1fd2e229
Revises: 7c35e8b0bd40
Create Date: 2026-11-13 17:22:18.414197

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "beef1fd2e229"
down_revision: str | Sequence[str] | None = "7c35e8b0bd40"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column("tasks", sa.Column("instruction", sa.String(length=1000), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column("tasks", "instruction")
