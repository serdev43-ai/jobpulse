"""Structured JSON logging.

Every log line is one JSON object, so logs can be grepped with `jq` locally and shipped to any
log store later. Context such as `run_id`, `source` or `partition` is bound once with
`bind_context(...)` and then appears on every line emitted in that context (contextvars work
across asyncio tasks).
"""

from __future__ import annotations

import logging
import sys
from typing import Any

import structlog

_configured = False


def configure_logging(level: str = "INFO", *, json: bool = True) -> None:
    """Configure structlog + stdlib logging once per process."""
    global _configured
    if _configured:
        return
    log_level = logging.getLevelNamesMapping().get(level.upper(), logging.INFO)
    renderer: structlog.typing.Processor = (
        structlog.processors.JSONRenderer() if json else structlog.dev.ConsoleRenderer()
    )
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            structlog.processors.StackInfoRenderer(),
            structlog.processors.format_exc_info,
            renderer,
        ],
        wrapper_class=structlog.make_filtering_bound_logger(log_level),
        logger_factory=structlog.PrintLoggerFactory(file=sys.stderr),
        cache_logger_on_first_use=True,
    )
    # Libraries that use stdlib logging (httpx, dlt, dagster) go to stderr at WARNING+.
    logging.basicConfig(level=max(log_level, logging.WARNING), stream=sys.stderr)
    _configured = True


def get_logger(name: str | None = None, **initial: Any) -> structlog.stdlib.BoundLogger:
    """Return a lazy logger; `name` becomes the `module` field.

    Initial values are passed to `structlog.get_logger` (not `.bind()`), so module-level loggers
    stay lazy proxies and pick up the configuration done later in `configure_logging`.
    """
    if name:
        initial = {"module": name, **initial}
    logger: structlog.stdlib.BoundLogger = structlog.get_logger(**initial)
    return logger


def bind_context(**values: Any) -> None:
    """Attach values (run_id, source, partition...) to all following log lines."""
    structlog.contextvars.bind_contextvars(**values)


def clear_context() -> None:
    structlog.contextvars.clear_contextvars()
