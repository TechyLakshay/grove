"""conversation auto approve.

The web chat's Ask / Auto switch: with Auto, actions in that chat run without an approval card.

Revision ID: 9d4a6b2e1f58
Revises: 7c1e5d2a9f03
Create Date: 2026-12-24 17:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "9d4a6b2e1f58"
down_revision: str | Sequence[str] | None = "7c1e5d2a9f03"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add conversations.auto_approve; every existing chat keeps asking (false)."""
    op.add_column(
        "conversations",
        sa.Column("auto_approve", sa.Boolean(), server_default=sa.text("false"), nullable=False),
    )


def downgrade() -> None:
    """Remove conversations.auto_approve."""
    op.drop_column("conversations", "auto_approve")
