"""Structured logging: readable text in development, JSON lines in production."""

import logging
import sys

import structlog
from structlog.typing import FilteringBoundLogger, Processor

from grove.core.config import AppEnvironment, LogLevel

TIMESTAMP_FORMAT = "iso"


def configure_logging(log_level: LogLevel, environment: AppEnvironment) -> None:
    """Set up structlog and the standard logging module. Call once at startup."""
    level_number = logging.getLevelNamesMapping()[log_level]

    structlog.configure(
        processors=build_processors(environment),
        wrapper_class=structlog.make_filtering_bound_logger(level_number),
        logger_factory=structlog.PrintLoggerFactory(),
        cache_logger_on_first_use=True,
    )
    # Libraries like uvicorn and SQLAlchemy use the standard logging module.
    logging.basicConfig(format="%(message)s", stream=sys.stdout, level=level_number, force=True)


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
