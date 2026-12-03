"""Email-code login and the private session file, without the MCP transport."""

from __future__ import annotations

import json
import logging
import os
import secrets
from pathlib import Path

import pytest

from roborock_mcp.auth import (
    MOCK_LOCAL_KEY,
    MOCK_LOGIN_CODE,
    MOCK_TOKEN,
    _pending_login_path,
    auth_status,
    complete_login,
    logout,
    request_login_code,
    reset_pending,
)
from roborock_mcp.errors import RoborockMcpError
from roborock_mcp.redact import install_log_safety, register_secret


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


def test_library_log_records_are_scrubbed(caplog: pytest.LogCaptureFixture) -> None:
    install_log_safety()
    register_secret(MOCK_TOKEN)
    library = logging.getLogger("roborock.web_api")
    with caplog.at_level(logging.WARNING, logger="roborock"):
        library.warning("saw %s", MOCK_TOKEN)
        try:
            raise ValueError(f"rejected {MOCK_TOKEN}")
        except ValueError:
            library.exception("login failed")
    assert len(caplog.records) == 2
    assert MOCK_TOKEN not in caplog.text
    assert caplog.text.count("[redacted]") >= 2


async def test_mock_login_does_not_construct_a_live_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _isolate(monkeypatch, tmp_path / "session.json")

    def boom(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("live Roborock client was constructed")

    import roborock.web_api as web_api

    monkeypatch.setattr(web_api, "RoborockApiClient", boom)
    await request_login_code("reviewer@example.com")
    await complete_login("reviewer@example.com", MOCK_LOGIN_CODE)
    assert not _pending_login_path().exists()


class _FakeUserData:
    def as_dict(self) -> dict[str, object]:
        return {
            "token": "live-session-token-sentinel",
            "local_key": "live-local-key-sentinel",
            "rriot": {"u": "live-user", "k": "live-local-key-sentinel"},
        }


class _FakeRoborockApiClient:
    """Rejects every code unless this client still has the identifier from request_code_v4."""

    clients: list[_FakeRoborockApiClient] = []
    requested: set[str] = set()
    login_identifiers: list[str] = []

    def __init__(self, username: str, base_url: str | None = None, session: object | None = None) -> None:
        self.username = username
        self._device_identifier = secrets.token_urlsafe(16)
        type(self).clients.append(self)

    async def request_code_v4(self) -> None:
        type(self).requested.add(self._device_identifier)

    async def code_login_v4(self, code: str) -> _FakeUserData:
        # Any code is accepted when the device identifier is the one that requested it.
        type(self).login_identifiers.append(self._device_identifier)
        if not isinstance(code, str) or self._device_identifier not in type(self).requested:
            from roborock.exceptions import RoborockInvalidCode

            raise RoborockInvalidCode("Invalid code - check your code and try again.")
        return _FakeUserData()

    @property
    async def base_url(self) -> str:
        return "https://usiot.example.test"


def _real_mode(monkeypatch: pytest.MonkeyPatch, path: Path) -> None:
    monkeypatch.delenv("ROBOROCK_MOCK", raising=False)
    monkeypatch.setenv("ROBOROCK_SESSION_PATH", str(path))
    reset_pending()


def _install_fake_client(monkeypatch: pytest.MonkeyPatch) -> type[_FakeRoborockApiClient]:
    import roborock.web_api as web_api

    _FakeRoborockApiClient.clients = []
    _FakeRoborockApiClient.requested = set()
    _FakeRoborockApiClient.login_identifiers = []
    monkeypatch.setattr(web_api, "RoborockApiClient", _FakeRoborockApiClient)
    return _FakeRoborockApiClient


def _freeze_time(monkeypatch: pytest.MonkeyPatch, now: float) -> dict[str, float]:
    clock = {"now": now}
    monkeypatch.setattr("roborock_mcp.auth.time.time", lambda: clock["now"])
    return clock


def _pending_payload() -> dict[str, object]:
    payload = json.loads(_pending_login_path().read_text(encoding="utf-8"))
    assert isinstance(payload, dict)
    return payload


async def test_same_process_login_reuses_the_client_that_requested_the_code(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "private" / "session.json"
    _real_mode(monkeypatch, path)
    fake = _install_fake_client(monkeypatch)

    sent = await request_login_code("reviewer@example.com")
    assert sent["delivery"] == "email"
    assert "live-session-token-sentinel" not in json.dumps(sent)
    pending = _pending_login_path()
    assert pending.is_file()
    assert pending.stat().st_mode & 0o777 == 0o600
    assert pending.parent.stat().st_mode & 0o777 == 0o700
    stored = _pending_payload()
    assert set(stored) == {"email", "device_identifier", "expires_at"}
    identifier = fake.clients[0]._device_identifier
    assert stored["device_identifier"] == identifier
    assert "token" not in stored
    assert "local_key" not in stored

    # The in-memory client has to be enough on its own. A second client would mint a new id.
    pending.unlink()
    completed = await complete_login("reviewer@example.com", "654321")
    assert completed["status"] == "logged_in"
    assert completed["mock"] is False
    assert identifier not in json.dumps(completed)
    assert len(fake.clients) == 1
    assert fake.login_identifiers == [identifier]
    assert not pending.exists()
    session = json.loads(path.read_text(encoding="utf-8"))
    assert session["mock"] is False
    assert session["user_data"]["token"] == "live-session-token-sentinel"

    with pytest.raises(RoborockMcpError, match="Request a login code"):
        await complete_login("reviewer@example.com", "654321")


async def test_restart_rebuilds_a_client_with_the_saved_device_identifier(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "private" / "session.json"
    _real_mode(monkeypatch, path)
    fake = _install_fake_client(monkeypatch)
    clock = _freeze_time(monkeypatch, 1_700_000_000.0)

    await request_login_code("Reviewer@Example.com")
    stored = _pending_payload()
    assert stored["email"] == "Reviewer@Example.com"
    assert stored["expires_at"] == clock["now"] + 15 * 60
    identifier = stored["device_identifier"]
    assert identifier == fake.clients[0]._device_identifier

    reset_pending()
    clock["now"] += 14 * 60
    completed = await complete_login("reviewer@example.com", "123456")
    assert completed["status"] == "logged_in"
    assert completed["mock"] is False
    assert len(fake.clients) == 2
    assert fake.clients[1].username == "Reviewer@Example.com"
    assert fake.login_identifiers == [identifier]
    assert not _pending_login_path().exists()
    session = json.loads(path.read_text(encoding="utf-8"))
    assert session["mock"] is False
    assert session["email"] == "reviewer@example.com"


async def test_saved_device_identifier_expires_after_fifteen_minutes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _real_mode(monkeypatch, tmp_path / "private" / "session.json")
    fake = _install_fake_client(monkeypatch)
    clock = _freeze_time(monkeypatch, 1_700_000_000.0)

    await request_login_code("reviewer@example.com")
    reset_pending()
    clock["now"] += 15 * 60

    with pytest.raises(RoborockMcpError, match="Request a login code"):
        await complete_login("reviewer@example.com", "123456")
    assert not _pending_login_path().exists()
    assert len(fake.clients) == 1
    assert fake.login_identifiers == []
    assert not (tmp_path / "private" / "session.json").exists()


async def test_rebuilt_client_rejects_a_different_device_identifier(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    session = tmp_path / "private" / "session.json"
    _real_mode(monkeypatch, session)
    fake = _install_fake_client(monkeypatch)

    await request_login_code("reviewer@example.com")
    reset_pending()
    pending = _pending_login_path()
    payload = _pending_payload()
    payload["device_identifier"] = "not-the-identifier-that-requested-the-code"
    pending.write_text(json.dumps(payload), encoding="utf-8")

    with pytest.raises(RoborockMcpError, match="did not accept"):
        await complete_login("reviewer@example.com", "123456")
    assert not session.exists()
    assert pending.is_file()
    assert len(fake.clients) == 2
    assert fake.login_identifiers == ["not-the-identifier-that-requested-the-code"]


async def test_logout_deletes_the_pending_device_identifier(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _real_mode(monkeypatch, tmp_path / "private" / "session.json")
    _install_fake_client(monkeypatch)

    await request_login_code("reviewer@example.com")
    assert _pending_login_path().is_file()
    logged_out = await logout()
    assert "No saved session" in logged_out["message"]
    assert not _pending_login_path().exists()
    with pytest.raises(RoborockMcpError, match="Request a login code"):
        await complete_login("reviewer@example.com", "123456")


async def test_real_login_replaces_a_leftover_mock_session(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "private" / "session.json"
    _isolate(monkeypatch, path)
    await request_login_code("reviewer@example.com")
    await complete_login("reviewer@example.com", MOCK_LOGIN_CODE)
    assert json.loads(path.read_text(encoding="utf-8"))["mock"] is True

    monkeypatch.delenv("ROBOROCK_MOCK")
    from roborock_mcp.devices import get_backend

    with pytest.raises(RoborockMcpError, match="created in mock mode"):
        await get_backend()

    fake = _install_fake_client(monkeypatch)
    await request_login_code("reviewer@example.com")
    completed = await complete_login("reviewer@example.com", "123456")
    assert completed["mock"] is False
    stored = json.loads(path.read_text(encoding="utf-8"))
    assert stored["mock"] is False
    assert stored["user_data"]["token"] == "live-session-token-sentinel"
    assert MOCK_TOKEN not in path.read_text(encoding="utf-8")
    assert len(fake.clients) == 1

    async def live(session: object) -> str:
        from roborock_mcp.auth import Session

        assert isinstance(session, Session)
        assert session.mock is False
        return "live-backend"

    monkeypatch.setattr("roborock_mcp.devices.get_live_backend", live)
    assert await get_backend() == "live-backend"
