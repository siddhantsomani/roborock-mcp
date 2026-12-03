"""Keep tokens, passwords, and local keys out of tool results and logs."""

from __future__ import annotations

import logging
from typing import Any

_MIN_SECRET_LENGTH = 8
_SENSITIVE_PARTS = ("token", "password", "passwd", "secret", "local_key", "localkey")
_secrets: set[str] = set()
_installed = False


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
    cleaned = text
    for secret in _secrets:
        if secret in cleaned:
            cleaned = cleaned.replace(secret, "[redacted]")
    return cleaned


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


class RedactFilter(logging.Filter):
    """Rewrite log records so registered secrets never reach stderr."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            rendered = record.getMessage()
        except Exception:
            rendered = str(record.msg)
        record.msg = redact_text(rendered)
        record.args = ()
        return True


def install_log_safety() -> None:
    """Send Roborock library logs through the redacting filter and quiet them."""
    global _installed
    if _installed:
        return
    _installed = True
    logging.getLogger("roborock").setLevel(logging.WARNING)
    logging.getLogger().addFilter(RedactFilter())
