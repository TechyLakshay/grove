"""split tasks into todos and schedules.

One `tasks` table did three jobs (to-do, reminder, scheduled action). Now:
- todos: things the owner does (same IDs as before, so old "#7" still means the same thing).
- schedules: things that happen at a time, once or repeating.
- schedule_runs: one row per firing; unique per occurrence, so nothing fires twice.

See plan/data-model.md.

Revision ID: 16af5a035e37
Revises: beef1fd2e229
Create Date: 2026-11-15 23:34:27.754634

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from pydantic import ValidationError
from sqlalchemy.dialects import postgresql

from grove.core.config import load_settings

# revision identifiers, used by Alembic.
revision: str = "16af5a035e37"
down_revision: str | Sequence[str] | None = "beef1fd2e229"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Old tasks without a time were saved at 9:00 owner time; only other times were really said.
OLD_DEFAULT_TIME = "09:00"


def owner_timezone() -> str:
    """The owner's timezone, to turn old due times into local dates."""
    try:
        return load_settings().timezone
    except ValidationError:
        # No .env (e.g. a fresh test database): there are no old rows to convert anyway.
        return "UTC"


def created_and_updated() -> list[sa.Column]:
    """The created_at / updated_at columns every table has."""
    return [
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    ]


def status_column(name: str, *values: str) -> sa.Column:
    """A status column stored as text, like the other enums."""
    enum = sa.Enum(*values, name=name, native_enum=False, length=20)
    return sa.Column("status", enum, nullable=False)


def create_todos() -> None:
    """Create the todos table."""
    op.create_table(
        "todos",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(length=300), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        status_column("todostatus", "open", "done", "dropped"),
        sa.Column("due_text", sa.String(length=100), nullable=True),
        sa.Column("due_on", sa.Date(), nullable=True),
        sa.Column("due_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("source_message_id", sa.BigInteger(), nullable=True),
        *created_and_updated(),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["source_message_id"],
            ["messages.id"],
            name=op.f("fk_todos_source_message_id_messages"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_todos_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_todos")),
    )
    op.create_index("ix_todos_user_id_status", "todos", ["user_id", "status"], unique=False)


def create_schedules() -> None:
    """Create the schedules and schedule_runs tables."""
    op.create_table(
        "schedules",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column(
            "kind",
            sa.Enum(
                "reminder", "action", "brief", name="schedulekind", native_enum=False, length=20
            ),
            nullable=False,
        ),
        sa.Column("title", sa.String(length=300), nullable=False),
        sa.Column("instruction", sa.String(length=1000), nullable=True),
        sa.Column("todo_id", sa.BigInteger(), nullable=True),
        sa.Column("when_text", sa.String(length=100), nullable=False),
        sa.Column("repeat", sa.String(length=50), nullable=True),
        sa.Column("next_run_at", sa.DateTime(timezone=True), nullable=True),
        status_column("schedulestatus", "active", "finished", "cancelled"),
        *created_and_updated(),
        sa.ForeignKeyConstraint(
            ["todo_id"], ["todos.id"], name=op.f("fk_schedules_todo_id_todos"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_schedules_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_schedules")),
    )
    op.create_index(
        "ix_schedules_status_next_run_at", "schedules", ["status", "next_run_at"], unique=False
    )
    op.create_table(
        "schedule_runs",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("schedule_id", sa.BigInteger(), nullable=False),
        sa.Column("due_at", sa.DateTime(timezone=True), nullable=False),
        status_column("runstatus", "running", "sent", "failed", "skipped"),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(
            ["schedule_id"],
            ["schedules.id"],
            name=op.f("fk_schedule_runs_schedule_id_schedules"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_schedule_runs")),
        sa.UniqueConstraint("schedule_id", "due_at", name="uq_schedule_runs_schedule_id_due_at"),
    )
    op.create_index(
        op.f("ix_schedule_runs_schedule_id"), "schedule_runs", ["schedule_id"], unique=False
    )


def copy_tasks_to_new_tables() -> None:
    """Move old tasks: to-dos keep their IDs; open reminders and actions become schedules."""
    timezone = {"timezone": owner_timezone(), "default_time": OLD_DEFAULT_TIME}
    op.execute(
        sa.text("""
        INSERT INTO todos (id, user_id, title, status, due_text, due_on, due_at,
                           source_message_id, created_at, updated_at, closed_at)
        SELECT id, user_id, title,
               CASE status WHEN 'cancelled' THEN 'dropped' ELSE status END,
               due,
               (due_at AT TIME ZONE :timezone)::date,
               CASE WHEN (due_at AT TIME ZONE :timezone)::time <> CAST(:default_time AS time)
                    THEN due_at END,
               source_message_id, created_at, updated_at, completed_at
        FROM tasks WHERE instruction IS NULL
        """).bindparams(**timezone)
    )
    # Keep new to-do IDs after the copied ones.
    op.execute(
        "SELECT setval(pg_get_serial_sequence('todos', 'id'), COALESCE(MAX(id), 1)) FROM todos"
    )
    op.execute("""
        INSERT INTO schedules (user_id, kind, title, todo_id, when_text, next_run_at, status)
        SELECT user_id, 'reminder', title, id, due, due_at, 'active'
        FROM tasks
        WHERE status = 'open' AND instruction IS NULL AND due_at IS NOT NULL
          AND reminded_at IS NULL AND due_at > now()
    """)
    op.execute("""
        INSERT INTO schedules (user_id, kind, title, instruction, when_text, next_run_at, status)
        SELECT user_id, 'action', title, instruction, due, due_at, 'active'
        FROM tasks
        WHERE status = 'open' AND instruction IS NOT NULL AND due_at > now()
    """)


def upgrade() -> None:
    """Create todos, schedules, and schedule_runs, move the old tasks, drop tasks."""
    create_todos()
    create_schedules()
    copy_tasks_to_new_tables()
    op.drop_index(op.f("ix_tasks_user_id_status"), table_name="tasks")
    op.drop_table("tasks")


def create_old_tasks_table() -> None:
    """Create the old tasks table again."""
    op.create_table(
        "tasks",
        sa.Column("id", sa.BIGINT(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.INTEGER(), nullable=False),
        sa.Column("title", sa.VARCHAR(length=300), nullable=False),
        sa.Column("status", sa.VARCHAR(length=20), nullable=False),
        sa.Column("due", sa.VARCHAR(length=100), nullable=True),
        sa.Column("source_message_id", sa.BIGINT(), nullable=True),
        *created_and_updated(),
        sa.Column("completed_at", postgresql.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("due_at", postgresql.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("reminded_at", postgresql.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("instruction", sa.VARCHAR(length=1000), nullable=True),
        sa.ForeignKeyConstraint(
            ["source_message_id"],
            ["messages.id"],
            name=op.f("fk_tasks_source_message_id_messages"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_tasks_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_tasks")),
    )
    op.create_index(op.f("ix_tasks_user_id_status"), "tasks", ["user_id", "status"], unique=False)


def downgrade() -> None:
    """Put to-dos and one-time actions back into tasks. Repeating schedules are lost."""
    create_old_tasks_table()
    op.execute("""
        INSERT INTO tasks (id, user_id, title, status, due, due_at, source_message_id,
                           created_at, updated_at, completed_at)
        SELECT id, user_id, title,
               CASE status WHEN 'dropped' THEN 'cancelled' ELSE status END,
               due_text, COALESCE(due_at, due_on::timestamptz), source_message_id,
               created_at, updated_at, closed_at
        FROM todos
    """)
    op.execute(
        "SELECT setval(pg_get_serial_sequence('tasks', 'id'), COALESCE(MAX(id), 1)) FROM tasks"
    )
    op.execute("""
        INSERT INTO tasks (user_id, title, status, due, due_at, instruction)
        SELECT user_id, title, 'open', when_text, next_run_at, instruction
        FROM schedules
        WHERE kind = 'action' AND status = 'active' AND repeat IS NULL
    """)
    op.drop_index(op.f("ix_schedule_runs_schedule_id"), table_name="schedule_runs")
    op.drop_table("schedule_runs")
    op.drop_index("ix_schedules_status_next_run_at", table_name="schedules")
    op.drop_table("schedules")
    op.drop_index("ix_todos_user_id_status", table_name="todos")
    op.drop_table("todos")
