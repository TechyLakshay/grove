"""Tests for loading settings in `grove.core.config`."""

from pathlib import Path

import pytest
from pydantic import ValidationError

from grove.core.config import AppEnvironment, Settings, load_environment

FAKE_PASSWORD = "fake-password"


def make_settings(**overrides: object) -> Settings:
    """Create settings without reading the real `.env` file.

    Args:
        **overrides: Field values to set on top of a fake password.

    Returns:
        A settings object built only from the given values and the environment.
    """
    values = {"postgres_password": FAKE_PASSWORD, **overrides}
    return Settings(_env_file=None, **values)


def test_defaults_are_used_when_only_password_is_given() -> None:
    """Optional settings fall back to their defaults."""
    settings = make_settings()

    assert settings.app_env == AppEnvironment.DEVELOPMENT
    assert settings.log_level == "INFO"
    assert settings.postgres_port == 5432


def test_missing_password_raises_error(monkeypatch: pytest.MonkeyPatch) -> None:
    """Settings refuse to load without a Postgres password."""
    monkeypatch.delenv("POSTGRES_PASSWORD", raising=False)

    with pytest.raises(ValidationError, match="postgres_password"):
        Settings(_env_file=None)


def test_environment_variables_override_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    """Values are read from environment variables."""
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("POSTGRES_PORT", "5434")

    settings = make_settings()

    assert settings.app_env == AppEnvironment.PRODUCTION
    assert settings.postgres_port == 5434


def test_invalid_log_level_raises_error() -> None:
    """An unknown log level is rejected."""
    with pytest.raises(ValidationError, match="log_level"):
        make_settings(log_level="LOUD")


def test_database_url_escapes_special_characters() -> None:
    """Special characters in the password do not break the URL."""
    settings = make_settings(postgres_password="p@ss/word", postgres_port=5434)

    assert settings.database_url == "postgresql+asyncpg://grove:p%40ss%2Fword@localhost:5434/grove"


def test_password_is_hidden_when_printed() -> None:
    """The password never shows up in the settings' text form."""
    settings = make_settings()

    assert FAKE_PASSWORD not in repr(settings)
    assert FAKE_PASSWORD not in str(settings.postgres_password)


def test_redis_url_is_built_from_host_and_port() -> None:
    """The Redis URL combines host and port."""
    settings = make_settings(redis_host="redis", redis_port=6380)

    assert settings.redis_url == "redis://redis:6380"


def test_load_environment_reads_the_env_file(tmp_path: Path) -> None:
    """Values from the `.env` file are included."""
    env_file = tmp_path / ".env"
    env_file.write_text("GROVE_TEST_KEY=from-file\n", encoding="utf-8")

    assert load_environment(env_file)["GROVE_TEST_KEY"] == "from-file"


def test_real_environment_wins_over_env_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A real environment variable overrides the same name in the `.env` file."""
    env_file = tmp_path / ".env"
    env_file.write_text("GROVE_TEST_KEY=from-file\n", encoding="utf-8")
    monkeypatch.setenv("GROVE_TEST_KEY", "from-environment")

    assert load_environment(env_file)["GROVE_TEST_KEY"] == "from-environment"


def test_missing_env_file_is_treated_as_empty(tmp_path: Path) -> None:
    """A missing `.env` file is not an error."""
    environment = load_environment(tmp_path / "missing.env")

    assert "GROVE_TEST_KEY" not in environment
