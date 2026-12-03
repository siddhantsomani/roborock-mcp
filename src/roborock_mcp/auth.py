"""Email-code login and a private session file.

Roborock has no public OAuth. The session file holds the tokens the library needs
to reconnect. Tool results and logs never include those values.

Roborock binds the emailed code to the client that requested it. That client is
kept until login finishes. If the process restarts in between, a private file
next to the session stores the client's device identifier for 15 minutes. The
file is not a session and never holds a token.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from roborock_mcp.errors import NOT_LOGGED_IN, RoborockMcpError
from roborock_mcp.redact import install_log_safety, redact_text, register_secrets

MOCK_LOGIN_CODE = "424242"
MOCK_TOKEN = "mock-session-token-sentinel"
MOCK_LOCAL_KEY = "mock-local-key-sentinel"

_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_PENDING_LOGIN_TTL_SECONDS = 15 * 60
_UNREADABLE = "The saved session file is unreadable. Log out and sign in again with a fresh email code."
_NEED_CODE = "Request a login code first with roborock_request_login_code, then pass the 6-digit code here."


@dataclass
class _PendingLogin:
    """One in-progress sign-in. Real logins keep the client that requested the code."""

    client: Any | None = None


_pending: dict[str, _PendingLogin] = {}


def mock_enabled() -> bool:
    return os.environ.get("ROBOROCK_MOCK", "").strip().lower() in {"1", "true", "yes", "on"}


def session_path() -> Path:
    override = os.environ.get("ROBOROCK_SESSION_PATH")
    if override:
        return Path(override).expanduser()
    return Path.home() / ".roborock-mcp" / "session.json"


def _pending_login_path() -> Path:
    return session_path().with_name("pending-login.json")


def reset_pending() -> None:
    """Clear in-memory login challenges. Used by tests. Does not touch the pending file."""
    _pending.clear()


@dataclass
class Session:
    email: str
    mock: bool
    base_url: str | None
    user_data: dict[str, Any]

    def to_json(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_json(cls, payload: dict[str, Any]) -> Session:
        email = payload.get("email")
        user_data = payload.get("user_data")
        if not isinstance(email, str) or not isinstance(user_data, dict):
            raise RoborockMcpError(_UNREADABLE)
        base_url = payload.get("base_url")
        return cls(
            email=email,
            mock=bool(payload.get("mock")),
            base_url=base_url if isinstance(base_url, str) else None,
            user_data=user_data,
        )


def _write_private(path: Path, payload: str) -> None:
    parent = path.parent
    parent_existed = parent.exists()
    parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    # Tighten a directory we created, and the default session directory on every save.
    # Leave an existing shared parent (for example /tmp) alone.
    if not parent_existed or parent == Path.home() / ".roborock-mcp":
        os.chmod(parent, 0o700)
    # mkstemp creates the file 0600 under a fresh name, so a planted file or symlink is never reused.
    fd, temporary = tempfile.mkstemp(dir=parent, prefix=path.name + ".")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(payload)
        os.replace(temporary, path)
    except BaseException:
        Path(temporary).unlink(missing_ok=True)
        raise


def _delete_pending_file() -> None:
    _pending_login_path().unlink(missing_ok=True)


def _clear_login_attempt(email_key: str | None = None) -> None:
    """Drop the in-memory client and the device-identifier file."""
    if email_key is None:
        _pending.clear()
    else:
        _pending.pop(email_key, None)
    _delete_pending_file()


def _remember_device_identifier(username: str, device_identifier: str) -> None:
    """Save the identifier the emailed code is bound to. Never write a token here."""
    payload = {
        "email": username,
        "device_identifier": device_identifier,
        "expires_at": time.time() + _PENDING_LOGIN_TTL_SECONDS,
    }
    _write_private(_pending_login_path(), json.dumps(payload, indent=2) + "\n")


def _saved_device_identifier(email_key: str) -> tuple[str, str] | None:
    """Return ``(username, device identifier)`` while the pending login is still valid."""
    path = _pending_login_path()
    if not path.is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        _delete_pending_file()
        return None
    if not isinstance(payload, dict):
        _delete_pending_file()
        return None
    email = payload.get("email")
    identifier = payload.get("device_identifier")
    expires_at = payload.get("expires_at")
    if (
        not isinstance(email, str)
        or not email
        or not isinstance(identifier, str)
        or not identifier
        or isinstance(expires_at, bool)
        or not isinstance(expires_at, (int, float))
    ):
        _delete_pending_file()
        return None
    if time.time() >= float(expires_at):
        _delete_pending_file()
        return None
    if email.lower() != email_key:
        return None
    return email, identifier


def load_session() -> Session | None:
    path = session_path()
    if not path.is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise RoborockMcpError(_UNREADABLE) from exc
    if not isinstance(payload, dict):
        raise RoborockMcpError(_UNREADABLE)
    session = Session.from_json(payload)
    register_secrets(session.user_data)
    return session


def save_session(session: Session) -> None:
    register_secrets(session.user_data)
    _write_private(session_path(), json.dumps(session.to_json(), indent=2) + "\n")


def require_session() -> Session:
    session = load_session()
    if session is None:
        raise RoborockMcpError(NOT_LOGGED_IN)
    return session


def _normalize_email(email: str) -> str:
    cleaned = email.strip()
    if not _EMAIL.fullmatch(cleaned):
        raise RoborockMcpError("Enter the email address on the Roborock account, like name@example.com.")
    return cleaned


def _normalize_code(code: str) -> str:
    cleaned = code.strip()
    if not re.fullmatch(r"\d{6}", cleaned):
        raise RoborockMcpError("Enter the 6-digit code from the Roborock email.")
    return cleaned


def _mock_user_data() -> dict[str, Any]:
    return {
        "token": MOCK_TOKEN,
        "local_key": MOCK_LOCAL_KEY,
        "rriot": {"u": "mock-user", "k": MOCK_LOCAL_KEY},
    }


def _client_for_code_login(email_key: str) -> Any:
    """Reuse the client that requested the code, or rebuild one with its saved identifier."""
    pending = _pending.get(email_key)
    if pending is not None and pending.client is not None:
        return pending.client
    saved = _saved_device_identifier(email_key)
    if saved is None:
        raise RoborockMcpError(_NEED_CODE)
    username, identifier = saved
    from roborock.web_api import RoborockApiClient

    client = RoborockApiClient(username=username)
    # header_clientid is derived from this value. A fresh client would mint a new one
    # and Roborock would reject the code with response 2018.
    client._device_identifier = identifier
    return client


async def request_login_code(email: str) -> dict[str, Any]:
    """Send a one-time code, or stage the mock code when ROBOROCK_MOCK=1."""
    install_log_safety()
    normalized = _normalize_email(email)
    key = normalized.lower()
    if mock_enabled():
        _pending[key] = _PendingLogin()
        return {
            "status": "code_sent",
            "email": normalized,
            "delivery": "mock",
            "message": (
                "Mock mode is on, so no email was sent and no network call was made. "
                f"Complete login with code {MOCK_LOGIN_CODE}."
            ),
        }

    from roborock.exceptions import RoborockException
    from roborock.web_api import RoborockApiClient

    client = RoborockApiClient(username=normalized)
    try:
        await client.request_code_v4()
    except RoborockException as exc:
        raise RoborockMcpError(
            "Roborock could not send a login code. Check the email address and try again in a few minutes. "
            f"({redact_text(str(exc))})"
        ) from exc
    _pending[key] = _PendingLogin(client=client)
    identifier = getattr(client, "_device_identifier", None)
    if isinstance(identifier, str) and identifier:
        _remember_device_identifier(normalized, identifier)
    return {
        "status": "code_sent",
        "email": normalized,
        "delivery": "email",
        "message": "Roborock sent a 6-digit code to that email. Pass it to roborock_complete_login.",
    }


async def complete_login(email: str, code: str) -> dict[str, Any]:
    """Exchange the email code for a session file. The session contents are not returned."""
    install_log_safety()
    normalized = _normalize_email(email)
    verification = _normalize_code(code)
    key = normalized.lower()

    if mock_enabled():
        if key not in _pending:
            raise RoborockMcpError(_NEED_CODE)
        if verification != MOCK_LOGIN_CODE:
            raise RoborockMcpError(
                f"That code was not accepted. Mock mode expects {MOCK_LOGIN_CODE}. "
                "Request a code again if you are signing into a real account with ROBOROCK_MOCK unset."
            )
        save_session(
            Session(
                email=normalized,
                mock=True,
                base_url=None,
                user_data=_mock_user_data(),
            )
        )
        _clear_login_attempt(key)
        return {
            "status": "logged_in",
            "email": normalized,
            "mock": True,
            "session_path": str(session_path()),
            "message": "Mock session saved on this machine. Tokens stay in the session file and are not returned.",
        }

    from roborock.exceptions import RoborockException

    client = _client_for_code_login(key)
    try:
        user_data = await client.code_login_v4(verification)
        base_url = await client.base_url
    except RoborockException as exc:
        raise RoborockMcpError(
            "Roborock did not accept that code. Request a new code and try again. "
            "If the app asks you to accept an updated agreement, do that first. "
            f"({redact_text(str(exc))})"
        ) from exc
    # Replacing the file drops a mock session left from an earlier ROBOROCK_MOCK login.
    # list_devices treats that flag as a mock-only session and refuses live calls.
    save_session(
        Session(
            email=normalized,
            mock=False,
            base_url=base_url if isinstance(base_url, str) else None,
            user_data=user_data.as_dict(),
        )
    )
    _clear_login_attempt(key)
    return {
        "status": "logged_in",
        "email": normalized,
        "mock": False,
        "session_path": str(session_path()),
        "message": "Logged in. The session is stored on this machine and was not included in this result.",
    }


def auth_status() -> dict[str, Any]:
    session = load_session()
    return {
        "logged_in": session is not None,
        "email": session.email if session else None,
        "mock": session.mock if session else False,
        "mock_mode": mock_enabled(),
        "session_path": str(session_path()),
        "message": f"Logged in as {session.email}." if session else NOT_LOGGED_IN,
    }


async def logout() -> dict[str, Any]:
    # Imported here because devices imports this module.
    from roborock_mcp.devices import shutdown_live

    await shutdown_live()
    _clear_login_attempt()
    path = session_path()
    if not path.is_file():
        return {"status": "logged_out", "message": "No saved session was found."}
    path.unlink()
    return {"status": "logged_out", "message": "Logged out and deleted the local session file."}
