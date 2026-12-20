"""schedule conversation.

A schedule remembers the chat it was set up in, so its result (a reminder, or the answer to a
scheduled action) is delivered back into that chat instead of a new Telegram conversation.

Revision ID: 7c1e5d2a9f03
Revises: 3b8f2c1d9a47
Create Date: 2026-12-18 14:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "7c1e5d2a9f03"
down_revision: str | Sequence[str] | None = "3b8f2c1d9a47"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add schedules.conversation_id; old schedules keep it empty (they go to Telegram)."""
    op.add_column("schedules", sa.Column("conversation_id", sa.Integer(), nullable=True))
    op.create_foreign_key(
        op.f("fk_schedules_conversation_id_conversations"),
        "schedules",
        "conversations",
        ["conversation_id"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    """Remove schedules.conversation_id."""
    op.drop_constraint(
        op.f("fk_schedules_conversation_id_conversations"), "schedules", type_="foreignkey"
    )
    op.drop_column("schedules", "conversation_id")
