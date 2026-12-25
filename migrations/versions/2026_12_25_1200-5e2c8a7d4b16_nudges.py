"""nudges.

What Grove told the owner unasked, so check-ins keep a daily limit and never repeat themselves.

Revision ID: 5e2c8a7d4b16
Revises: 9d4a6b2e1f58
Create Date: 2026-12-25 12:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "5e2c8a7d4b16"
down_revision: str | Sequence[str] | None = "9d4a6b2e1f58"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create the nudges table."""
    op.create_table(
        "nudges",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("source_id", sa.String(length=300), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_nudges_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_nudges")),
    )
    op.create_index("ix_nudges_user_id_created_at", "nudges", ["user_id", "created_at"])


def downgrade() -> None:
    """Drop the nudges table."""
    op.drop_index("ix_nudges_user_id_created_at", table_name="nudges")
    op.drop_table("nudges")
