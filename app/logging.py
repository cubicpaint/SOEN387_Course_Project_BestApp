"""Small JSON log formatter; request bodies and credential values are never logged."""

from contextvars import ContextVar

import json
import logging
from datetime import datetime, timezone


request_correlation = ContextVar("request_correlation", default=None)


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "event": getattr(record, "event", record.getMessage()),
        }
        for name in ("job_id", "notification_type", "outcome", "attempt", "correlation_id", "method", "path", "status_code", "duration_ms", "exception_type"):
            if hasattr(record, name):
                entry[name] = getattr(record, name)
        return json.dumps(entry)


def configure_logging() -> None:
    logger = logging.getLogger("bestapp")
    if not any(getattr(handler, "bestapp_json", False) for handler in logger.handlers):
        handler = logging.StreamHandler()
        handler.setFormatter(JsonFormatter())
        handler.bestapp_json = True
        logger.addHandler(handler)
    logger.setLevel(logging.INFO)
