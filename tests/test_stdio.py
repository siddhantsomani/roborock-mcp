"""End-to-end stdio JSON-RPC: initialize, tools/list, and real tool calls."""

from __future__ import annotations

import os
import sys
from pathlib import Path

from mcp import Client, StdioServerParameters

from roborock_mcp.auth import MOCK_LOCAL_KEY, MOCK_LOGIN_CODE, MOCK_TOKEN
from tests.helpers import as_payload


async def test_stdio_initialize_list_and_call(tmp_path: Path) -> None:
    session = tmp_path / "session.json"
    src = str(Path("src").resolve())
    env = {
        "ROBOROCK_MOCK": "1",
        "ROBOROCK_SESSION_PATH": str(session),
        "PYTHONPATH": src + os.pathsep + os.environ.get("PYTHONPATH", ""),
    }
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "roborock_mcp"],
        env=env,
    )
    async with Client(params, mode="legacy") as client:
        info = client.server_info
        assert info is not None
        assert info.name == "roborock"
        assert client.protocol_version
        listed = await client.list_tools()
        names = {tool.name for tool in listed.tools}
        assert "list_devices" in names
        assert "roborock_complete_login" in names

        requested = as_payload(await client.call_tool("roborock_request_login_code", {"email": "reviewer@example.com"}))
        assert MOCK_LOGIN_CODE in requested["message"]
        completed = as_payload(
            await client.call_tool(
                "roborock_complete_login",
                {"email": "reviewer@example.com", "code": MOCK_LOGIN_CODE},
            )
        )
        assert completed["mock"] is True
        assert MOCK_TOKEN not in json_text(completed)

        devices = as_payload(await client.call_tool("list_devices", {}))
        assert devices["devices"][0]["name"] == "Roborock Qrevo S"

        status = as_payload(await client.call_tool("get_status", {}))
        assert status["state"] == "charging"
        assert status["battery"] == 86

        started = as_payload(await client.call_tool("start_clean", {"fan_power": "turbo"}))
        assert started["status"] == "cleaning"
        running = as_payload(await client.call_tool("get_status", {}))
        assert running["state"] == "cleaning"
        assert running["fan_power"] == "turbo"

        paused = as_payload(await client.call_tool("pause_clean", {}))
        assert paused["status"] == "paused"
        held = as_payload(await client.call_tool("get_status", {}))
        assert held["state"] == "paused"
        assert held["clean_area_m2"] == running["clean_area_m2"]

        docked = as_payload(await client.call_tool("return_to_dock", {}))
        assert docked["status"] == "returning"
        heading_home = as_payload(await client.call_tool("get_status", {}))
        assert heading_home["state"] == "returning"

    assert session.is_file()
    assert session.stat().st_mode & 0o777 == 0o600
    stored = session.read_text(encoding="utf-8")
    assert MOCK_TOKEN in stored
    assert MOCK_LOCAL_KEY in stored


def json_text(payload: dict) -> str:
    import json

    return json.dumps(payload)
