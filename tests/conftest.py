"""Shared pytest fixtures."""

import asyncio
import os
import re
from collections.abc import AsyncIterator, Mapping

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import text
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from grove.core.config import Settings
from grove.core.database import Base, create_database_engine, create_session_factory

# Another name lets several test runs go side by side (each empties its own database), e.g.
# GROVE_TEST_DATABASE=grove_test_2.
TEST_DATABASE_PREFIX = "grove_test"
TEST_DATABASE_NAME = os.environ.get("GROVE_TEST_DATABASE", TEST_DATABASE_PREFIX)
# Tests delete everything in it, so it must never be the real one.
if not re.fullmatch(rf"{TEST_DATABASE_PREFIX}\w*", TEST_DATABASE_NAME):
    raise ValueError(f"GROVE_TEST_DATABASE must start with {TEST_DATABASE_PREFIX!r}.")
# Postgres always has this database, so we can connect to it to create the test database.
ADMIN_DATABASE_NAME = "postgres"
ALEMBIC_CONFIG_PATH = "alembic.ini"


# Evals (tests/evals/) run the real model, so a quick run can use fewer attempts per task.
DEFAULT_EVAL_ATTEMPTS = 3


def pytest_addoption(parser: pytest.Parser) -> None:
    """Add --eval-attempts for the evals (uv run pytest -m eval --eval-attempts 1)."""
    parser.addoption(
        "--eval-attempts",
        type=int,
        default=DEFAULT_EVAL_ATTEMPTS,
        help="How many times each eval task runs (evals only run with -m eval).",
    )


def pytest_asyncio_loop_factories(
    config: pytest.Config, item: pytest.Item
) -> Mapping[str, type[asyncio.AbstractEventLoop]]:
    """Run async tests on the selector loop, like the app, because psycopg needs it on Windows."""
    return {"selector": asyncio.SelectorEventLoop}


@pytest.fixture(autouse=True)
def clear_grove_environment_variables(monkeypatch: pytest.MonkeyPatch) -> None:
    """Remove Grove's settings variables so tests never depend on the machine they run on."""
    for field_name in Settings.model_fields:
        monkeypatch.delenv(field_name.upper(), raising=False)


async def create_test_database_if_missing(settings: Settings) -> None:
    """Create the test database next to the real one, if it does not exist yet."""
    admin_settings = settings.model_copy(update={"postgres_db": ADMIN_DATABASE_NAME})
    # CREATE DATABASE cannot run inside a transaction, hence AUTOCOMMIT.
    engine = create_async_engine(admin_settings.database_url, isolation_level="AUTOCOMMIT")
    try:
        async with engine.connect() as connection:
            exists = await connection.scalar(
                text("SELECT 1 FROM pg_database WHERE datname = :name"),
                {"name": TEST_DATABASE_NAME},
            )
            if not exists:
                await connection.execute(text(f'CREATE DATABASE "{TEST_DATABASE_NAME}"'))
    finally:
        await engine.dispose()


def make_alembic_config(database_url: str) -> Config:
    """Alembic config that migrates the given database instead of the one in .env."""
    alembic_config = Config(ALEMBIC_CONFIG_PATH)
    alembic_config.attributes["database_url"] = database_url
    return alembic_config


@pytest.fixture(scope="session")
def test_database_url() -> str:
    """Create and migrate the test database once per test run, and return its URL."""
    settings = Settings().model_copy(update={"postgres_db": TEST_DATABASE_NAME})
    try:
        asyncio.run(create_test_database_if_missing(settings))
    except (OSError, OperationalError) as error:
        # On CI the database must be there, so a missing one is a failure, not a skip.
        if os.environ.get("CI"):
            raise
        pytest.skip(f"Postgres is not reachable (run `docker compose up -d postgres`): {error}")
    command.upgrade(make_alembic_config(settings.database_url), "head")
    return settings.database_url


@pytest.fixture
async def database_session_factory(
    test_database_url: str,
) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    """A session factory for the test database. All tables are emptied after the test."""
    engine = create_database_engine(test_database_url)
    try:
        yield create_session_factory(engine)
        async with engine.begin() as connection:
            table_names = ", ".join(table.name for table in Base.metadata.sorted_tables)
            await connection.execute(text(f"TRUNCATE {table_names} RESTART IDENTITY CASCADE"))
    finally:
        await engine.dispose()


@pytest.fixture
async def database_session(
    database_session_factory: async_sessionmaker[AsyncSession],
) -> AsyncIterator[AsyncSession]:
    """An open session on the test database."""
    async with database_session_factory() as session:
        yield session


@pytest.fixture
def test_checkpointer_url(test_database_url: str) -> str:
    """The test database as a URL for LangGraph's checkpointer."""
    return (
        Settings().model_copy(update={"postgres_db": TEST_DATABASE_NAME}).checkpointer_database_url
    )
