"""Application settings, loaded from environment variables and the `.env` file."""

import os
from enum import StrEnum
from pathlib import Path
from typing import Literal
from urllib.parse import quote

from dotenv import dotenv_values
from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

ENV_FILE_PATH = ".env"
# asyncpg is the async Postgres driver SQLAlchemy will use in Phase 1.
DATABASE_URL_SCHEME = "postgresql+asyncpg"
REDIS_URL_SCHEME = "redis"

LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR"]


class AppEnvironment(StrEnum):
    """Where Grove is running, which changes things like the log format."""

    DEVELOPMENT = "development"
    PRODUCTION = "production"


class Settings(BaseSettings):
    """All configuration values Grove needs, read from the environment.

    Each field matches an environment variable of the same name in upper case,
    for example `postgres_password` is read from `POSTGRES_PASSWORD`.
    """

    model_config = SettingsConfigDict(
        env_file=ENV_FILE_PATH,
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_env: AppEnvironment = AppEnvironment.DEVELOPMENT
    log_level: LogLevel = "INFO"
    models_config_path: Path = Path("config/models.yaml")

    postgres_user: str = "grove"
    postgres_password: SecretStr
    postgres_db: str = "grove"
    postgres_host: str = "localhost"
    postgres_port: int = 5432

    redis_host: str = "localhost"
    redis_port: int = 6379

    @property
    def database_url(self) -> str:
        """Build the SQLAlchemy connection URL for Postgres.

        The result contains the password, so it must never be logged.

        Returns:
            The connection URL, for example
            `postgresql+asyncpg://grove:secret@localhost:5432/grove`.
        """
        user = quote(self.postgres_user, safe="")
        password = quote(self.postgres_password.get_secret_value(), safe="")
        host_and_port = f"{self.postgres_host}:{self.postgres_port}"
        return f"{DATABASE_URL_SCHEME}://{user}:{password}@{host_and_port}/{self.postgres_db}"

    @property
    def redis_url(self) -> str:
        """Build the connection URL for Redis.

        Returns:
            The connection URL, for example `redis://localhost:6379`.
        """
        return f"{REDIS_URL_SCHEME}://{self.redis_host}:{self.redis_port}"


def load_environment(env_file_path: Path = Path(ENV_FILE_PATH)) -> dict[str, str]:
    """Combine the `.env` file with the real environment variables.

    Real environment variables win over the file, the same rule pydantic-settings uses.
    Provider API keys are read from here rather than from `Settings`, so adding a provider
    never requires changing `Settings`.

    Args:
        env_file_path: Location of the `.env` file. A missing file is treated as empty.

    Returns:
        All variables as a plain dict. Variables with no value in the file are left out.
    """
    file_values = dotenv_values(env_file_path)
    values_with_content = {name: value for name, value in file_values.items() if value is not None}
    return {**values_with_content, **os.environ}


def load_settings() -> Settings:
    """Load settings from the environment and the `.env` file.

    Call this once at startup and pass the result to the services that need it.

    Returns:
        The validated settings.

    Raises:
        pydantic.ValidationError: If a required value is missing or a value is invalid.
    """
    return Settings()
