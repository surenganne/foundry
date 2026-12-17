"""JSON logging with mandatory redaction.

Output keeps the legacy pino shape ({"level":30,"time":<ms>,"service":"foundry","module":…,"msg":…}) so existing log
pipelines keep working. Nothing credential-like may reach a log line: secrets in keys, bearer tokens, JWTs, `fnd_` API
keys and URL userinfo are scrubbed from every message and extra field.
"""

from __future__ import annotations

import json
import logging
import re
import sys
import time
from contextvars import ContextVar
from typing import Any

request_id_var: ContextVar[str | None] = ContextVar("request_id", default=None)

_SENSITIVE_KEY = re.compile(r"(authorization|cookie|password|passwd|secret|token|api[-_]?key|credential|hash)", re.I)
_VALUE_PATTERNS: list[tuple[re.Pattern[str], str]] = [
    (re.compile(r"\beyJ[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]*"), "<jwt>"),
    (re.compile(r"\bfnd_[A-Za-z0-9_]{6,}"), "<apikey>"),
    (re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]+"), r"\1 <redacted>"),
    (re.compile(r"(\b[a-z][a-z0-9+.-]*://)[^/\s:@]+(?::[^/\s@]*)?@"), r"\1<redacted>@"),
]
_HANDLER_NAME = "foundry-json"
_LEVELS = {"DEBUG": 20, "INFO": 30, "WARNING": 40, "ERROR": 50, "CRITICAL": 60}
_RESERVED = set(logging.LogRecord("", 0, "", 0, "", (), None).__dict__) | {"message", "asctime", "taskName"}


def redact_text(text: str) -> str:
    for pattern, repl in _VALUE_PATTERNS:
        text = pattern.sub(repl, text)
    return text


def redact(value: Any, key: str | None = None) -> Any:
    if key is not None and _SENSITIVE_KEY.search(key):
        return "<redacted>"
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, dict):
        return {str(k): redact(v, str(k)) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [redact(v) for v in value]
    return value


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry: dict[str, Any] = {
            "level": _LEVELS.get(record.levelname, 30),
            "time": int(record.created * 1000),
            "service": "foundry",
            "module": record.name.removeprefix("foundry."),
            "msg": redact_text(record.getMessage()),
        }
        if (rid := request_id_var.get()) is not None:
            entry["requestId"] = rid
        for k, v in record.__dict__.items():
            if k not in _RESERVED and not k.startswith("_"):
                entry[k] = redact(v, k)
        if record.exc_info and record.exc_info[1] is not None:
            exc = record.exc_info[1]
            entry["err"] = {"type": type(exc).__name__, "message": redact_text(str(exc))}
        return json.dumps(entry, default=str, separators=(",", ":"))


def configure_logging(level: str = "info") -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.set_name(_HANDLER_NAME)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    for existing in [h for h in root.handlers if h.get_name() == _HANDLER_NAME]:  # idempotent; leave foreign handlers
        root.removeHandler(existing)
    root.addHandler(handler)
    root.setLevel(level.upper() if level.upper() in _LEVELS else "INFO")
    # requests are logged by RequestContextMiddleware (path only, never the query)
    logging.getLogger("uvicorn.access").disabled = True
    # httpx/httpcore log full outbound URLs at INFO (OIDC discovery/token URLs can carry codes in the query)
    for chatty in ("httpx", "httpcore"):
        logging.getLogger(chatty).setLevel(logging.WARNING)


def now_ms() -> int:
    return int(time.time() * 1000)
