"""Alembic setup: connects to Grove's database and compares it with our table classes."""

import asyncio
from logging.config import fileConfig

from alembic import context
from sqlalchemy import pool
from sqlalchemy.engine import Connection
from sqlalchemy.ext.asyncio import create_async_engine

from grove.core.config import load_settings
from grove.core.database import Base

if context.config.config_file_name is not None:
    fileConfig(context.config.config_file_name)

# The URL comes from .env through Settings, so the password is never written in alembic.ini.
# Tests pass their own URL through `config.attributes` to migrate a separate test database.
DATABASE_URL = context.config.attributes.get("database_url") or load_settings().database_url


def run_migrations_offline() -> None:
    """Print the migration SQL instead of running it (`alembic upgrade head --sql`)."""
    context.configure(
        url=DATABASE_URL,
        target_metadata=Base.metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations(connection: Connection) -> None:
    """Run the migrations on an open connection."""
    context.configure(connection=connection, target_metadata=Base.metadata)
    with context.begin_transaction():
        context.run_migrations()


async def run_migrations_online() -> None:
    """Connect to the database and run the migrations."""
    # NullPool: a migration is a one-off run, so there is no point keeping connections open.
    engine = create_async_engine(DATABASE_URL, poolclass=pool.NullPool)
    async with engine.connect() as connection:
        await connection.run_sync(run_migrations)
    await engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    asyncio.run(run_migrations_online())
