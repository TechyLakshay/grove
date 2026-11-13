"""Structured logging: readable text in development, JSON lines in production."""

import logging
import sys

import structlog
from structlog.typing import FilteringBoundLogger, Processor

from grove.core.config import AppEnvironment, LogLevel

TIMESTAMP_FORMAT = "iso"
# LOG_LEVEL is for Grove's own logs only. At DEBUG, libraries print whole requests: the OpenAI
# and Groq clients log every prompt (the owner's personal data) and httpx logs Telegram URLs
# (which hold the bot token). So libraries only ever show warnings and errors.
LIBRARY_LOG_LEVEL = logging.WARNING


def configure_logging(log_level: LogLevel, environment: AppEnvironment) -> None:
    """Set up structlog and the standard logging module. Call once at startup."""
    level_number = logging.getLevelNamesMapping()[log_level]

    structlog.configure(
        processors=build_processors(environment),
        wrapper_class=structlog.make_filtering_bound_logger(level_number),
        logger_factory=structlog.PrintLoggerFactory(),
        cache_logger_on_first_use=True,
    )
    # Libraries use the standard logging module; Grove's own logs go through structlog above.
    # (uvicorn has its own handlers, so its startup lines still show.)
    logging.basicConfig(
        format="%(message)s", stream=sys.stdout, level=LIBRARY_LOG_LEVEL, force=True
    )


def build_processors(environment: AppEnvironment) -> list[Processor]:
    """Return the steps that turn a log call into an output line."""
    shared_processors: list[Processor] = [
        structlog.contextvars.merge_contextvars,
        structlog.processors.add_log_level,
        structlog.processors.TimeStamper(fmt=TIMESTAMP_FORMAT, utc=True),
        structlog.processors.StackInfoRenderer(),
    ]
    if environment == AppEnvironment.PRODUCTION:
        return [
            *shared_processors,
            structlog.processors.dict_tracebacks,
            structlog.processors.JSONRenderer(),
        ]
    return [*shared_processors, structlog.dev.ConsoleRenderer()]


def get_logger(name: str) -> FilteringBoundLogger:
    """Return a logger. Use like `get_logger(__name__).info("saved", message_id=42)`."""
    return structlog.get_logger(logger_name=name)
