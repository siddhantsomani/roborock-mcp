"""MCP tool definitions.

Docstrings are the descriptions the assistant sees. Results are plain JSON objects.
"""

from __future__ import annotations

import functools
from collections.abc import Awaitable, Callable
from typing import Any

from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from roborock_mcp.auth import auth_status, complete_login, logout, request_login_code
from roborock_mcp.devices import get_backend
from roborock_mcp.redact import redact, redact_text
from roborock_mcp.selection import coerce_rooms

_Tool = Callable[..., Awaitable[dict[str, Any]]]


def _install(server: MCPServer) -> Callable[[_Tool], _Tool]:
    """Register a tool whose results and errors are scrubbed of secrets."""

    def decorate(fn: _Tool) -> _Tool:
        @functools.wraps(fn)
        async def wrapper(*args: Any, **kwargs: Any) -> dict[str, Any]:
            try:
                return redact(await fn(*args, **kwargs))
            except Exception as exc:
                # Expected failures carry their own message. Anything else (a library error that
                # slipped through, a bug) is still reported through the same redaction.
                raise ToolError(redact_text(str(exc)) or type(exc).__name__) from exc

        server.tool()(wrapper)
        return fn

    return decorate


def register_tools(server: MCPServer) -> None:
    """Register every Roborock tool on ``server``."""

    @_install(server)
    async def roborock_request_login_code(email: str) -> dict[str, Any]:
        """Send a Roborock email login code.

        Roborock has no OAuth. Pass the account email. In mock mode
        (ROBOROCK_MOCK=1) no email is sent; the result tells you the mock code.
        """
        return await request_login_code(email)

    @_install(server)
    async def roborock_complete_login(email: str, code: str) -> dict[str, Any]:
        """Finish email-code login and store the session locally.

        The session file is mode 0600 under ~/.roborock-mcp/session.json, or
        ROBOROCK_SESSION_PATH. Tokens are not included in the result.
        """
        return await complete_login(email, code)

    @_install(server)
    async def roborock_auth_status() -> dict[str, Any]:
        """Report whether a Roborock session is saved. Does not return tokens."""
        return auth_status()

    @_install(server)
    async def roborock_logout() -> dict[str, Any]:
        """Delete the local Roborock session file."""
        return await logout()

    @_install(server)
    async def list_devices() -> dict[str, Any]:
        """List vacuums on the account: name, device_id, model, online, and protocol."""
        backend = await get_backend()
        return await backend.list_devices()

    @_install(server)
    async def get_status(device_id: str | None = None) -> dict[str, Any]:
        """Read battery, state, dock, charging, water boxes, mop mode, and any error.

        device_id is optional when the account has exactly one vacuum.
        State is one of charging, cleaning, paused, returning, docked, idle, emptying, washing, or error.
        dock is charging, full, idle, returning, dusting, or off peak waiting.
        charging is true only while the battery is actively charging.
        clear_water_box and dirty_water_box are null when this model has no water box.
        error and dock_error use the names python-roborock already gives those codes.
        """
        backend = await get_backend()
        return await backend.get_status(device_id)

    @_install(server)
    async def get_rooms(device_id: str | None = None) -> dict[str, Any]:
        """Map room names to segment ids using home data and the vacuum's room mapping.

        device_id is optional when the account has exactly one vacuum.
        """
        backend = await get_backend()
        return await backend.get_rooms(device_id)

    @_install(server)
    async def start_clean(
        device_id: str | None = None,
        fan_power: str | int | None = None,
        mop_mode: str | int | None = None,
    ) -> dict[str, Any]:
        """Start a full clean. Confirm with the user before calling this.

        Optional fan_power: quiet, balanced, turbo, max, max_plus, or gentle (off is an alias of gentle).
        A numeric code for one of those modes is also accepted.
        Optional mop_mode: off, low, medium, high, or a route such as standard or deep.
        device_id is optional when the account has exactly one vacuum.
        """
        backend = await get_backend()
        return await backend.start_clean(device_id, fan_power, mop_mode)

    @_install(server)
    async def clean_rooms(
        rooms: list[str | int] | str | int,
        repeat: int = 1,
        device_id: str | None = None,
    ) -> dict[str, Any]:
        """Clean one or more rooms by name or segment id. Confirm with the user first.

        repeat is 1, 2, or 3. device_id is optional when the account has exactly one vacuum.
        """
        backend = await get_backend()
        return await backend.clean_rooms(device_id, coerce_rooms(rooms), repeat)

    @_install(server)
    async def pause_clean(device_id: str | None = None) -> dict[str, Any]:
        """Pause the current clean. device_id is optional for a single vacuum."""
        backend = await get_backend()
        return await backend.pause_clean(device_id)

    @_install(server)
    async def resume_clean(device_id: str | None = None) -> dict[str, Any]:
        """Resume a paused clean. device_id is optional for a single vacuum."""
        backend = await get_backend()
        return await backend.resume_clean(device_id)

    @_install(server)
    async def stop_clean(device_id: str | None = None) -> dict[str, Any]:
        """Stop the current clean and leave the vacuum idle. device_id is optional for a single vacuum."""
        backend = await get_backend()
        return await backend.stop_clean(device_id)

    @_install(server)
    async def return_to_dock(device_id: str | None = None) -> dict[str, Any]:
        """Send the vacuum back to its dock. device_id is optional for a single vacuum."""
        backend = await get_backend()
        return await backend.return_to_dock(device_id)

    @_install(server)
    async def find_me(device_id: str | None = None) -> dict[str, Any]:
        """Play the locator sound so someone can find the vacuum. device_id is optional for a single vacuum."""
        backend = await get_backend()
        return await backend.find_me(device_id)

    @_install(server)
    async def empty_dustbin(device_id: str | None = None) -> dict[str, Any]:
        """Empty the dustbin at the dock. Confirm with the user first.

        Returns a clear error when this model or dock cannot auto-empty.
        The vacuum should be docked. device_id is optional for a single vacuum.
        """
        backend = await get_backend()
        return await backend.empty_dustbin(device_id)

    @_install(server)
    async def wash_mop(device_id: str | None = None) -> dict[str, Any]:
        """Wash the mop at the dock. Confirm with the user first.

        Returns a clear error when this model or dock cannot wash a mop.
        The vacuum should be docked. device_id is optional for a single vacuum.
        """
        backend = await get_backend()
        return await backend.wash_mop(device_id)

    @_install(server)
    async def get_consumables(device_id: str | None = None) -> dict[str, Any]:
        """Remaining life for the filter, main brush, side brush, and sensors.

        device_id is optional when the account has exactly one vacuum.
        """
        backend = await get_backend()
        return await backend.get_consumables(device_id)

    @_install(server)
    async def get_clean_summary(device_id: str | None = None) -> dict[str, Any]:
        """Total cleans, area, and duration, plus recent clean records.

        device_id is optional when the account has exactly one vacuum.
        """
        backend = await get_backend()
        return await backend.get_clean_summary(device_id)

    @_install(server)
    async def set_fan_power(fan_power: str | int, device_id: str | None = None) -> dict[str, Any]:
        """Set fan power: quiet, balanced, turbo, max, max_plus, or gentle (off is an alias of gentle).

        A numeric code for one of those modes is also accepted.
        off sends the same suction code as gentle and is reported as gentle.
        device_id is optional when the account has exactly one vacuum.
        """
        backend = await get_backend()
        return await backend.set_fan_power(device_id, fan_power)

    @_install(server)
    async def set_mop_mode(mop_mode: str | int, device_id: str | None = None) -> dict[str, Any]:
        """Set water-box intensity (off, low, medium, high) or mop route (standard, deep, deep_plus, fast).

        Returns a clear error when the model has no mop. device_id is optional for a single vacuum.
        """
        backend = await get_backend()
        return await backend.set_mop_mode(device_id, mop_mode)
