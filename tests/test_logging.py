"""Tests for the logging setup in `grove.core.logging`."""

import json
import logging
from collections.abc import Iterator

import pytest
import structlog

from grove.core.config import AppEnvironment
from grove.core.logging import configure_logging, get_logger


@pytest.fixture(autouse=True)
def reset_structlog() -> Iterator[None]:
    """Undo logging configuration after each test so tests stay independent."""
    yield
    structlog.reset_defaults()


def test_production_logs_are_json(capsys: pytest.CaptureFixture[str]) -> None:
    """Production output is one JSON object per line, including extra fields."""
    configure_logging("INFO", AppEnvironment.PRODUCTION)

    get_logger("tests").info("message_saved", conversation_id=42)

    log_line = json.loads(capsys.readouterr().out)
    assert log_line["event"] == "message_saved"
    assert log_line["conversation_id"] == 42
    assert log_line["level"] == "info"
    assert log_line["logger_name"] == "tests"
    assert "timestamp" in log_line


def test_messages_below_log_level_are_dropped(capsys: pytest.CaptureFixture[str]) -> None:
    """Debug messages are hidden when the level is WARNING."""
    configure_logging("WARNING", AppEnvironment.PRODUCTION)
    logger = get_logger("tests")

    logger.debug("hidden")
    logger.warning("shown")

    output = capsys.readouterr().out
    assert "hidden" not in output
    assert "shown" in output


def test_development_logs_are_readable_text(capsys: pytest.CaptureFixture[str]) -> None:
    """Development output is plain text, not JSON."""
    configure_logging("INFO", AppEnvironment.DEVELOPMENT)

    get_logger("tests").info("server_started", port=8000)

    output = capsys.readouterr().out
    assert "server_started" in output
    assert "port" in output
    assert not output.lstrip().startswith("{")


def test_http_request_urls_are_not_logged_at_debug(capsys: pytest.CaptureFixture[str]) -> None:
    """Request URLs can hold secrets (the Telegram token), so HTTP logs stay quiet at DEBUG."""
    configure_logging("DEBUG", AppEnvironment.DEVELOPMENT)

    logging.getLogger("httpx").info("HTTP Request: POST https://api.telegram.org/botSECRET/x")

    assert "SECRET" not in capsys.readouterr().out
