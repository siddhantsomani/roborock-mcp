"""The backend switch: the in-memory home in mock mode, otherwise the live account.

Device tools call :func:`get_backend`. Mock mode never imports or constructs a Roborock client.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING, Any, Protocol

from roborock_mcp.auth import Session, mock_enabled, require_session
from roborock_mcp.errors import RoborockMcpError
from roborock_mcp.redact import install_log_safety

if TYPE_CHECKING:
    from roborock_mcp.live import LiveBackend

Result = dict[str, Any]


class Backend(Protocol):
    """What the tools need from a vacuum account. The live and mock backends both provide it."""

    async def list_devices(self) -> Result: ...
    async def get_status(self, device_id: str | None) -> Result: ...
    async def get_rooms(self, device_id: str | None) -> Result: ...
    async def start_clean(
        self, device_id: str | None, fan_power: str | int | None, mop_mode: str | int | None
    ) -> Result: ...
    async def clean_rooms(self, device_id: str | None, rooms: list[str | int], repeat: int) -> Result: ...
    async def pause_clean(self, device_id: str | None) -> Result: ...
    async def resume_clean(self, device_id: str | None) -> Result: ...
    async def stop_clean(self, device_id: str | None) -> Result: ...
    async def return_to_dock(self, device_id: str | None) -> Result: ...
    async def find_me(self, device_id: str | None) -> Result: ...
    async def empty_dustbin(self, device_id: str | None) -> Result: ...
    async def wash_mop(self, device_id: str | None) -> Result: ...
    async def get_consumables(self, device_id: str | None) -> Result: ...
    async def get_clean_summary(self, device_id: str | None) -> Result: ...
    async def set_fan_power(self, device_id: str | None, fan_power: str | int) -> Result: ...
    async def set_mop_mode(self, device_id: str | None, mop_mode: str | int) -> Result: ...


_live: LiveBackend | None = None
_live_lock = asyncio.Lock()


async def shutdown_live() -> None:
    """Close the cached cloud session, if one is open."""
    global _live
    async with _live_lock:
        backend, _live = _live, None
    if backend is not None:
        await backend.aclose()


async def get_live_backend(session: Session) -> LiveBackend:
    """Return the cached live backend, replacing it when the saved session has changed."""
    global _live
    from roborock_mcp.live import LiveBackend

    async with _live_lock:
        if _live is None or not _live.same_session(session):
            if _live is not None:
                await _live.aclose()
            _live = LiveBackend(session)
        return _live


async def get_backend() -> Backend:
    """Return the mock home or a live V1 session. Requires a saved login either way."""
    install_log_safety()
    session = require_session()
    if mock_enabled():
        from roborock_mcp.mock import get_mock_backend

        return get_mock_backend()
    if session.mock:
        raise RoborockMcpError(
            "This session was created in mock mode. Log out, unset ROBOROCK_MOCK, "
            "and sign in again with the email code."
        )
    return await get_live_backend(session)
