"""Small assertions around MCP tool results."""

from __future__ import annotations

import functools
import inspect
import json
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from mcp import Client
from mcp.types import CallToolResult

from roborock_mcp.server import build_server

ROOT = Path(__file__).resolve().parents[1]


def mcp_session(test_fn: Callable[..., Awaitable[Any]]) -> Callable[..., Awaitable[Any]]:
    """Open an in-process MCP client on the test's task.

    An async fixture cannot own the client: anyio cancel scopes must be exited
    from the task that entered them, and pytest-asyncio finalizes fixtures elsewhere.
    """

    @functools.wraps(test_fn)
    async def wrapper(*args: Any, **kwargs: Any) -> Any:
        async with Client(build_server(), mode="legacy") as client:
            return await test_fn(*args, client=client, **kwargs)

    signature = inspect.signature(test_fn)
    wrapper.__signature__ = signature.replace(  # type: ignore[attr-defined]
        parameters=[parameter for parameter in signature.parameters.values() if parameter.name != "client"]
    )
    return wrapper


def result_text(result: CallToolResult) -> str:
    parts: list[str] = []
    for block in result.content:
        text = getattr(block, "text", None)
        if isinstance(text, str):
            parts.append(text)
    return "\n".join(parts)


def as_payload(result: CallToolResult) -> dict[str, Any]:
    assert result.is_error is not True, result_text(result)
    structured = getattr(result, "structured_content", None)
    if isinstance(structured, dict):
        if set(structured) == {"result"} and isinstance(structured["result"], dict):
            return structured["result"]
        return structured
    text = result_text(result)
    payload = json.loads(text)
    assert isinstance(payload, dict)
    return payload


def as_error(result: CallToolResult) -> str:
    assert result.is_error is True
    return result_text(result)
