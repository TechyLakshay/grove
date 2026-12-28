"""quiet topics and pinned memories.

Which chat message a check-in became, what it was about, and whether the owner wants to hear
about that again; and memories the owner pinned.

Revision ID: e8a1c5d7f402
Revises: d3f6b8c1e294
Create Date: 2026-12-27 12:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "e8a1c5d7f402"
down_revision: str | Sequence[str] | None = "d3f6b8c1e294"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add the new columns."""
    op.add_column("nudges", sa.Column("message_id", sa.BigInteger(), nullable=True))
    op.create_foreign_key(
        op.f("fk_nudges_message_id_messages"),
        "nudges",
        "messages",
        ["message_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(op.f("ix_nudges_message_id"), "nudges", ["message_id"])
    op.add_column("nudges", sa.Column("topic", sa.String(length=100), nullable=True))
    op.add_column(
        "nudges", sa.Column("quiet", sa.Boolean(), server_default=sa.false(), nullable=False)
    )
    op.add_column(
        "memories", sa.Column("pinned", sa.Boolean(), server_default=sa.false(), nullable=False)
    )


def downgrade() -> None:
    """Remove the new columns."""
    op.drop_column("memories", "pinned")
    op.drop_column("nudges", "quiet")
    op.drop_column("nudges", "topic")
    op.drop_index(op.f("ix_nudges_message_id"), table_name="nudges")
    op.drop_constraint(op.f("fk_nudges_message_id_messages"), "nudges", type_="foreignkey")
    op.drop_column("nudges", "message_id")
