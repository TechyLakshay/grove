"""audit_log call key.

Each tool call that changes something is saved with a key (run ID + the model's tool call ID),
so a retried or resumed run can see the call already ran and does not do it twice.

Revision ID: 3b8f2c1d9a47
Revises: 16af5a035e37
Create Date: 2026-12-03 12:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "3b8f2c1d9a47"
down_revision: str | Sequence[str] | None = "16af5a035e37"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add audit_log.call_key with an index; old rows keep it empty."""
    op.add_column("audit_log", sa.Column("call_key", sa.String(length=200), nullable=True))
    op.create_index(op.f("ix_audit_log_call_key"), "audit_log", ["call_key"], unique=False)


def downgrade() -> None:
    """Remove audit_log.call_key."""
    op.drop_index(op.f("ix_audit_log_call_key"), table_name="audit_log")
    op.drop_column("audit_log", "call_key")
