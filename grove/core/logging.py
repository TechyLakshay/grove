"""Structured logging setup using structlog.

In development, logs are colored and easy to read. In production, each log line is a JSON
object so it can be searched and parsed by log tools.
"""

import logging
import sys

import structlog
from structlog.typing import FilteringBoundLogger, Processor

from grove.core.config import AppEnvironment, LogLevel

TIMESTAMP_FORMAT = "iso"


def configure_logging(log_level: LogLevel, environment: AppEnvironment) -> None:
    """Set up structlog and the standard `logging` module. Call once at startup.

    Args:
        log_level: The lowest level to output, for example "INFO".
        environment: Decides the output format: readable text or JSON.
    """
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
    """Build the list of steps that turn a log call into an output line.

    Args:
        environment: Production gets JSON output, development gets readable console output.

    Returns:
        The processors for structlog, in order.
    """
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
    """Get a logger for a module.

    Args:
        name: Usually `__name__`, so each log line shows where it came from.

    Returns:
        A structlog logger. Pass extra details as keyword arguments,
        for example `logger.info("message_saved", conversation_id=42)`.
    """
    return structlog.get_logger(logger_name=name)
