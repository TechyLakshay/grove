"""Application settings, loaded from environment variables and the `.env` file."""

import os
from datetime import date, datetime
from enum import StrEnum
from pathlib import Path
from typing import Literal
from urllib.parse import quote
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from dotenv import dotenv_values
from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ENV_FILE_PATH = ".env"
# asyncpg is the async Postgres driver SQLAlchemy will use.
DATABASE_URL_SCHEME = "postgresql+asyncpg"
# LangGraph's checkpointer uses psycopg, which takes a plain Postgres URL.
CHECKPOINTER_URL_SCHEME = "postgresql"
# Fail with a clear error instead of hanging when Postgres cannot be reached.
CHECKPOINTER_CONNECT_TIMEOUT_SECONDS = 10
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
    # Where the API listens. 127.0.0.1 = this machine only; the Docker image sets 0.0.0.0 so
    # other containers can reach it (its port is still published to localhost only).
    api_host: str = "127.0.0.1"
    api_port: int = Field(default=8000, ge=1, le=65535)
    models_config_path: Path = Path("config/models.yaml")
    # Outside apps Grove may use through MCP servers (see plan/connectors.md).
    connectors_config_path: Path = Path("config/connectors.yaml")
    # Owner-editable Markdown data (preferences, later lessons and skills). Git-ignored.
    grove_data_path: Path = Path("grove_data")
    # Grove's persona. Edit it to change how Grove talks; changes apply on the next message.
    identity_path: Path = Path("config/identity.md")
    # The owner's timezone, e.g. "Asia/Kolkata". Servers often run on UTC, so "today",
    # due dates, and memory dates use this instead of the machine's clock.
    timezone: str = "UTC"
    # Where web search results should come from, e.g. "in-en" (India) or "wt-wt" (no region).
    search_region: str = "wt-wt"
    # Grove's browser service (browser/ in Docker) for pages that need JavaScript.
    browser_service_url: str = "http://127.0.0.1:3010"
    # Sites Grove may use while signed in as the owner, comma-separated, e.g. "amazon.in".
    # The browser service reads the same variable and enforces it too.
    logged_in_sites: str = ""
    # Where the owner watches (and signs in to) Grove's signed-in browser.
    browser_viewer_url: str = "http://localhost:6080"
    # The worker's morning message (tasks due today, one focus), sent at this hour, owner's time.
    morning_brief_enabled: bool = True
    morning_brief_hour: int = Field(default=8, ge=0, le=23)
    # The evening wrap-up (what got done, what slips to tomorrow, one question), owner's time.
    evening_wrapup_enabled: bool = True
    evening_wrapup_hour: int = Field(default=21, ge=0, le=23)
    # Check-ins: every 30 minutes the worker looks at new email, today's calendar and due
    # to-dos, and messages the owner only when something matters.
    check_ins_enabled: bool = True
    check_in_daily_limit: int = Field(default=4, ge=0, le=20)
    # No check-ins between these hours (owner's time); reminders they set still arrive.
    quiet_hours_start: int = Field(default=22, ge=0, le=23)
    quiet_hours_end: int = Field(default=8, ge=0, le=23)

    @property
    def signed_in_sites(self) -> list[str]:
        """The LOGGED_IN_SITES setting as a list, e.g. ["amazon.in"]."""
        return [site.strip().lower() for site in self.logged_in_sites.split(",") if site.strip()]

    postgres_user: str = "grove"
    postgres_password: SecretStr
    postgres_db: str = "grove"
    # 127.0.0.1, not "localhost": psycopg tries IPv6 (::1) first, and Docker on Windows
    # silently drops that, so every connection waited minutes for a timeout.
    postgres_host: str = "127.0.0.1"
    postgres_port: int = 5432

    # 127.0.0.1 for the same reason as postgres_host: "localhost" tries IPv6 first and times out.
    redis_host: str = "127.0.0.1"
    redis_port: int = 6379

    # Both optional: without a token the bot does not start; without an owner ID the bot
    # only tells people their own ID, so the owner can find theirs.
    telegram_bot_token: SecretStr | None = None
    telegram_owner_id: int | None = None

    # The web app (web/). The owner's password, hashed with Argon2: `uv run grove-web-password`
    # prints this line. Without it the web app only shows how to set one.
    web_password_hash: SecretStr | None = None
    # Send the login cookie over HTTPS only. Turn on when the web app is opened over HTTPS
    # (e.g. through Tailscale); plain http://localhost needs it off.
    web_secure_cookies: bool = False
    # A login lasts this many days at most, and ends sooner after this many idle hours.
    web_session_days: int = Field(default=7, ge=1, le=90)
    web_session_idle_hours: int = Field(default=12, ge=1, le=24 * 30)
    # Other addresses the web app is opened from, comma-separated, e.g. the Tailscale one
    # "https://my-pc.tail1234.ts.net". Behind such a proxy Grove sees its own address as
    # 127.0.0.1:8000, so without this the same-site check would refuse every change.
    web_allowed_origins: str = ""

    # Langfuse tracing (docs/tracing.md): every agent run as a trace you can open and inspect.
    # Off unless both keys are set. Traces contain message text and leave this machine.
    langfuse_public_key: str | None = None
    langfuse_secret_key: SecretStr | None = None
    # Langfuse Cloud in the EU; https://us.cloud.langfuse.com for the US, or a self-hosted one.
    langfuse_base_url: str = "https://cloud.langfuse.com"

    @property
    def allowed_web_origins(self) -> set[str]:
        """WEB_ALLOWED_ORIGINS as a set of origins, without trailing slashes."""
        origins = self.web_allowed_origins.split(",")
        return {origin.strip().rstrip("/").lower() for origin in origins if origin.strip()}

    @field_validator("timezone")
    @classmethod
    def check_timezone(cls, timezone: str) -> str:
        """Reject a misspelled timezone at startup instead of on the first message."""
        try:
            ZoneInfo(timezone)
        # A folder name like "Asia" raises an OS error (PermissionError on Windows).
        except (ZoneInfoNotFoundError, ValueError, OSError) as error:
            raise ValueError(
                f"unknown timezone {timezone!r}; use a name like 'Asia/Kolkata' or 'UTC'"
            ) from error
        return timezone

    @property
    def database_url(self) -> str:
        """Postgres connection URL for SQLAlchemy. Contains the password, so never log it."""
        return self._postgres_url(DATABASE_URL_SCHEME)

    @property
    def checkpointer_database_url(self) -> str:
        """The same database, as a URL for LangGraph's checkpointer. Never log it either."""
        url = self._postgres_url(CHECKPOINTER_URL_SCHEME)
        return f"{url}?connect_timeout={CHECKPOINTER_CONNECT_TIMEOUT_SECONDS}"

    def _postgres_url(self, scheme: str) -> str:
        """Build a Postgres URL with the given scheme."""
        user = quote(self.postgres_user, safe="")
        password = quote(self.postgres_password.get_secret_value(), safe="")
        host_and_port = f"{self.postgres_host}:{self.postgres_port}"
        return f"{scheme}://{user}:{password}@{host_and_port}/{self.postgres_db}"

    @property
    def redis_url(self) -> str:
        """Redis connection URL."""
        return f"{REDIS_URL_SCHEME}://{self.redis_host}:{self.redis_port}"


class Clock:
    """Tells the time in the owner's timezone. Tests pass a fixed time instead."""

    def __init__(self, timezone: ZoneInfo, fixed_now: datetime | None = None) -> None:
        """Use the owner's timezone; `fixed_now` freezes the clock, for tests."""
        self.timezone = timezone
        self._fixed_now = fixed_now

    def now(self) -> datetime:
        """The current date and time where the owner is."""
        if self._fixed_now is not None:
            return self._fixed_now.astimezone(self.timezone)
        return datetime.now(self.timezone)

    def today(self) -> date:
        """Today's date where the owner is."""
        return self.now().date()

    def local(self, moment: datetime) -> datetime:
        """Show a stored (UTC) time in the owner's timezone."""
        return moment.astimezone(self.timezone)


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


def create_clock(settings: Settings) -> Clock:
    """Create the clock for the owner's configured timezone."""
    return Clock(ZoneInfo(settings.timezone))
