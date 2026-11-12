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
# asyncpg is the async Postgres driver SQLAlchemy will use.
DATABASE_URL_SCHEME = "postgresql+asyncpg"
REDIS_URL_SCHEME = "redis"

LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR"]


class AppEnvironment(StrEnum):
    """Where Grove is running; changes things like the log format."""

    DEVELOPMENT = "development"
    PRODUCTION = "production"


class Settings(BaseSettings):
    """Grove's settings. Each field is read from the env variable of the same name in caps."""

    model_config = SettingsConfigDict(
        env_file=ENV_FILE_PATH,
        env_file_encoding="utf-8",
        extra="ignore",
        # `TELEGRAM_OWNER_ID=` (left empty in .env) means "not set", not an invalid number.
        env_ignore_empty=True,
    )

    app_env: AppEnvironment = AppEnvironment.DEVELOPMENT
    log_level: LogLevel = "INFO"
    models_config_path: Path = Path("config/models.yaml")
    # Owner-editable Markdown data (preferences, later lessons and skills). Git-ignored.
    grove_data_path: Path = Path("grove_data")
    # Grove's persona. Edit it to change how Grove talks; changes apply on the next message.
    identity_path: Path = Path("config/identity.md")

    postgres_user: str = "grove"
    postgres_password: SecretStr
    postgres_db: str = "grove"
    postgres_host: str = "localhost"
    postgres_port: int = 5432

    redis_host: str = "localhost"
    redis_port: int = 6379

    # Both optional: without a token the bot does not start; without an owner ID the bot
    # only tells people their own ID, so the owner can find theirs.
    telegram_bot_token: SecretStr | None = None
    telegram_owner_id: int | None = None

    @property
    def database_url(self) -> str:
        """Postgres connection URL. Contains the password, so never log it."""
        user = quote(self.postgres_user, safe="")
        password = quote(self.postgres_password.get_secret_value(), safe="")
        host_and_port = f"{self.postgres_host}:{self.postgres_port}"
        return f"{DATABASE_URL_SCHEME}://{user}:{password}@{host_and_port}/{self.postgres_db}"

    @property
    def redis_url(self) -> str:
        """Redis connection URL."""
        return f"{REDIS_URL_SCHEME}://{self.redis_host}:{self.redis_port}"


def load_environment(env_file_path: Path = Path(ENV_FILE_PATH)) -> dict[str, str]:
    """Return the `.env` file values merged with real env variables (real ones win)."""
    # Provider API keys are read from here, not from Settings, so a new provider
    # never needs a new Settings field.
    file_values = dotenv_values(env_file_path)
    values_with_content = {name: value for name, value in file_values.items() if value is not None}
    return {**values_with_content, **os.environ}


def load_settings() -> Settings:
    """Load settings once at startup and pass them to the services that need them."""
    return Settings()
