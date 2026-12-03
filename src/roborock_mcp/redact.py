"""Keep tokens, passwords, and local keys out of tool results and logs."""

from __future__ import annotations

import logging
from typing import Any

_MIN_SECRET_LENGTH = 8
_SENSITIVE_PARTS = ("token", "password", "passwd", "secret", "local_key", "localkey")
_secrets: set[str] = set()
_installed = False
_TRACE_FORMATTER = logging.Formatter()


def register_secret(value: object) -> None:
    """Remember a secret so it is stripped if it ever reaches a result or log line."""
    if isinstance(value, str) and len(value) >= _MIN_SECRET_LENGTH:
        _secrets.add(value)


def register_secrets(payload: object) -> None:
    """Walk a session payload and register values stored under sensitive keys."""
    _walk(payload, key=None)


def _sensitive_key(key: str) -> bool:
    normalized = key.lower().replace("-", "_")
    return any(part in normalized for part in _SENSITIVE_PARTS)


def _walk(value: object, key: str | None) -> None:
    if isinstance(value, dict):
        for child_key, child in value.items():
            _walk(child, str(child_key))
        return
    if isinstance(value, list):
        for child in value:
            _walk(child, key)
        return
    if key is not None and _sensitive_key(key):
        register_secret(value)


def redact_text(text: str) -> str:
    for secret in _secrets:
        text = text.replace(secret, "[redacted]")
    return text


def redact(value: Any) -> Any:
    """Drop sensitive keys and scrub registered secret strings."""
    if isinstance(value, dict):
        cleaned: dict[str, Any] = {}
        for key, child in value.items():
            key_text = str(key)
            if _sensitive_key(key_text):
                continue
            cleaned[key_text] = redact(child)
        return cleaned
    if isinstance(value, list):
        return [redact(child) for child in value]
    if isinstance(value, str):
        return redact_text(value)
    return value


def _scrub(record: logging.LogRecord) -> None:
    try:
        rendered = record.getMessage()
    except Exception:
        rendered = str(record.msg)
    cleaned = redact_text(rendered)
    if cleaned != rendered:
        record.msg = cleaned
        record.args = ()
    if record.exc_info and record.exc_info[0] is not None:
        trace = _TRACE_FORMATTER.formatException(record.exc_info)
        cleaned_trace = redact_text(trace)
        if cleaned_trace != trace:
            # Keep the scrubbed text and drop the live exception so no handler re-renders it.
            record.exc_text = cleaned_trace
            record.exc_info = None


def install_log_safety() -> None:
    """Quiet the Roborock library and scrub registered secrets from every log record.

    A filter on the root logger would miss records from child loggers such as
    ``roborock.web_api``, because logger filters do not run on propagation. Wrapping
    the record factory covers every logger and handler.
    """
    global _installed
    if _installed:
        return
    _installed = True
    logging.getLogger("roborock").setLevel(logging.WARNING)
    create = logging.getLogRecordFactory()

    def create_scrubbed(*args: Any, **kwargs: Any) -> logging.LogRecord:
        record = create(*args, **kwargs)
        if _secrets:
            _scrub(record)
        return record

    logging.setLogRecordFactory(create_scrubbed)
