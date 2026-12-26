"""feedback.

The owner's thumbs up or down on Grove's replies.

Revision ID: d3f6b8c1e294
Revises: c4e9a7b2d815
Create Date: 2026-12-26 19:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "d3f6b8c1e294"
down_revision: str | Sequence[str] | None = "c4e9a7b2d815"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add the feedback table."""
    op.create_table(
        "feedback",
        sa.Column("message_id", sa.BigInteger(), nullable=False),
        sa.Column("vote", sa.String(length=20), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["message_id"],
            ["messages.id"],
            name=op.f("fk_feedback_message_id_messages"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("message_id", name=op.f("pk_feedback")),
    )


def downgrade() -> None:
    """Remove the feedback table."""
    op.drop_table("feedback")
