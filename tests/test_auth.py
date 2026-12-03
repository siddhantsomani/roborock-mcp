"""Email-code login and the private session file, without the MCP transport."""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path

import pytest

from roborock_mcp.auth import (
    MOCK_LOCAL_KEY,
    MOCK_LOGIN_CODE,
    MOCK_TOKEN,
    auth_status,
    complete_login,
    logout,
    request_login_code,
    reset_pending,
)
from roborock_mcp.errors import RoborockMcpError
from roborock_mcp.redact import RedactFilter, register_secret


def _isolate(monkeypatch: pytest.MonkeyPatch, path: Path) -> None:
    monkeypatch.setenv("ROBOROCK_MOCK", "1")
    monkeypatch.setenv("ROBOROCK_SESSION_PATH", str(path))
    reset_pending()


async def test_mock_login_writes_a_private_session_and_hides_secrets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / ".roborock-mcp" / "session.json"
    _isolate(monkeypatch, path)

    sent = await request_login_code("reviewer@example.com")
    assert sent["delivery"] == "mock"
    assert MOCK_LOGIN_CODE in sent["message"]
    assert MOCK_TOKEN not in json.dumps(sent)

    completed = await complete_login("reviewer@example.com", MOCK_LOGIN_CODE)
    assert completed["status"] == "logged_in"
    assert completed["mock"] is True
    rendered = json.dumps(completed)
    assert MOCK_TOKEN not in rendered
    assert MOCK_LOCAL_KEY not in rendered
    assert "local_key" not in rendered
    assert '"token"' not in rendered

    assert path.is_file()
    assert path.stat().st_mode & 0o777 == 0o600
    assert path.parent.stat().st_mode & 0o777 == 0o700
    stored = path.read_text(encoding="utf-8")
    assert MOCK_TOKEN in stored
    assert MOCK_LOCAL_KEY in stored

    status = auth_status()
    assert status["logged_in"] is True
    assert status["email"] == "reviewer@example.com"
    status_text = json.dumps(status)
    assert MOCK_TOKEN not in status_text
    assert MOCK_LOCAL_KEY not in status_text
    assert "local_key" not in status_text

    logged_out = await logout()
    assert logged_out["status"] == "logged_out"
    assert not path.exists()
    assert auth_status()["logged_in"] is False
    again = await logout()
    assert "No saved session" in again["message"]


async def test_login_rejects_a_bad_email_and_the_wrong_code(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _isolate(monkeypatch, tmp_path / "session.json")
    with pytest.raises(RoborockMcpError, match="email"):
        await request_login_code("not-an-email")
    await request_login_code("reviewer@example.com")
    with pytest.raises(RoborockMcpError, match="424242"):
        await complete_login("reviewer@example.com", "000000")
    with pytest.raises(RoborockMcpError, match="6-digit"):
        await complete_login("reviewer@example.com", "nope")


def test_status_when_logged_out_names_the_login_tools(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _isolate(monkeypatch, tmp_path / "session.json")
    status = auth_status()
    assert status["logged_in"] is False
    assert "roborock_request_login_code" in status["message"]
    assert "roborock_complete_login" in status["message"]


def test_existing_directory_permissions_are_left_alone(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    shared = tmp_path / "shared"
    shared.mkdir()
    os.chmod(shared, 0o755)
    monkeypatch.setenv("ROBOROCK_SESSION_PATH", str(shared / "session.json"))
    from roborock_mcp.auth import Session, save_session

    save_session(
        Session(
            email="reviewer@example.com",
            mock=True,
            base_url=None,
            user_data={"token": MOCK_TOKEN, "local_key": MOCK_LOCAL_KEY, "password": "mock-password-sentinel"},
        )
    )
    assert shared.stat().st_mode & 0o777 == 0o755
    assert (shared / "session.json").stat().st_mode & 0o777 == 0o600
    status = json.dumps(auth_status())
    assert "mock-password-sentinel" not in status
    assert MOCK_TOKEN not in status


def test_log_filter_scrubs_registered_secrets() -> None:
    register_secret(MOCK_TOKEN)
    record = logging.LogRecord("roborock_mcp", logging.INFO, __file__, 1, "saw %s", (MOCK_TOKEN,), None)
    assert RedactFilter().filter(record) is True
    assert MOCK_TOKEN not in record.getMessage()
    assert "[redacted]" in record.getMessage()


async def test_mock_login_does_not_construct_a_live_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _isolate(monkeypatch, tmp_path / "session.json")

    def boom(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("live Roborock client was constructed")

    import roborock.web_api as web_api

    monkeypatch.setattr(web_api, "RoborockApiClient", boom)
    await request_login_code("reviewer@example.com")
    await complete_login("reviewer@example.com", MOCK_LOGIN_CODE)
