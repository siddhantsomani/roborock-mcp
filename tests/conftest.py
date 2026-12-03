"""Shared fixtures. Every test talks to the in-memory vacuum unless it says otherwise."""

from __future__ import annotations

from pathlib import Path

import pytest

from roborock_mcp.auth import reset_pending
from roborock_mcp.mock import reset_mock_state


@pytest.fixture(autouse=True)
def session_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / ".roborock-mcp" / "session.json"
    monkeypatch.setenv("ROBOROCK_MOCK", "1")
    monkeypatch.setenv("ROBOROCK_SESSION_PATH", str(path))
    monkeypatch.delenv("ROBOROCK_MOCK_DEVICES", raising=False)
    reset_pending()
    reset_mock_state()
    return path
