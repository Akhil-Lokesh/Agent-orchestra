"""Structured logging.

One JSON object per line, every record carrying the fields you pass plus a
timestamp. Correlate with the trace via run_id / subtask ids.
"""
from __future__ import annotations

import json
import logging
import sys
import time
from typing import Any


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": round(time.time(), 3),
            "level": record.levelname,
            "event": record.getMessage(),
        }
        fields = getattr(record, "fields", None)
        if fields:
            payload.update(fields)
        return json.dumps(payload, default=str)


def get_logger(name: str = "orchestra", level: str | int = "INFO") -> logging.Logger:
    """Return the singleton structured logger, (re)setting its level.

    ``level`` accepts a name (``"DEBUG"``) or numeric level; it's applied on every
    call so ``LOG_LEVEL`` from config takes effect without re-importing.
    """
    logger = logging.getLogger(name)
    if not getattr(logger, "_orchestra_configured", False):
        handler = logging.StreamHandler(sys.stderr)
        handler.setFormatter(JsonFormatter())
        logger.addHandler(handler)
        logger.propagate = False
        logger._orchestra_configured = True  # type: ignore[attr-defined]
    resolved = level if isinstance(level, int) else getattr(logging, str(level).upper(), logging.INFO)
    logger.setLevel(resolved)
    return logger


def event(logger: logging.Logger, name: str, **fields: Any) -> None:
    """Emit one structured log line: event(log, 'worker.done', subtask='sub1', tokens=120)."""
    logger.info(name, extra={"fields": fields})


__all__ = ["JsonFormatter", "get_logger", "event"]
