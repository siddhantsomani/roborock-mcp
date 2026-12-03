"""Mock-mode tool coverage: auth, one vacuum, several vacuums, and failures."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from mcp import Client

from roborock_mcp.auth import MOCK_LOCAL_KEY, MOCK_LOGIN_CODE, MOCK_TOKEN
from roborock_mcp.mock import MockVacuum, get_mock_backend, reset_mock_state
from roborock_mcp.server import build_server
from tests.helpers import as_error, as_payload, mcp_session

EXPECTED_TOOLS = {
    "roborock_request_login_code",
    "roborock_complete_login",
    "roborock_auth_status",
    "roborock_logout",
    "list_devices",
    "get_status",
    "get_rooms",
    "start_clean",
    "clean_rooms",
    "pause_clean",
    "resume_clean",
    "stop_clean",
    "return_to_dock",
    "find_me",
    "empty_dustbin",
    "wash_mop",
    "get_consumables",
    "get_clean_summary",
    "set_fan_power",
    "set_mop_mode",
}


async def _login(client: Client, email: str = "reviewer@example.com") -> dict:
    requested = as_payload(await client.call_tool("roborock_request_login_code", {"email": email}))
    assert requested["delivery"] == "mock"
    assert MOCK_LOGIN_CODE in requested["message"]
    completed = as_payload(
        await client.call_tool(
            "roborock_complete_login",
            {"email": email, "code": MOCK_LOGIN_CODE},
        )
    )
    assert completed["status"] == "logged_in"
    assert completed["mock"] is True
    return completed


@mcp_session
async def test_tool_list_matches_the_public_surface(client: Client) -> None:
    listed = await client.list_tools()
    assert {tool.name for tool in listed.tools} == EXPECTED_TOOLS
    status = next(tool for tool in listed.tools if tool.name == "get_status")
    assert "device_id" in status.input_schema.get("properties", {})


@mcp_session
async def test_not_logged_in(client: Client) -> None:
    message = as_error(await client.call_tool("list_devices", {}))
    assert "Not logged in" in message
    assert "roborock_request_login_code" in message
    status = as_payload(await client.call_tool("roborock_auth_status", {}))
    assert status["logged_in"] is False


@mcp_session
async def test_login_rejects_a_bad_email_and_code(client: Client) -> None:
    assert "email" in as_error(await client.call_tool("roborock_request_login_code", {"email": "not-an-email"})).lower()
    as_payload(await client.call_tool("roborock_request_login_code", {"email": "reviewer@example.com"}))
    message = as_error(
        await client.call_tool(
            "roborock_complete_login",
            {"email": "reviewer@example.com", "code": "000000"},
        )
    )
    assert MOCK_LOGIN_CODE in message


@mcp_session
async def test_session_file_is_private_and_tokens_stay_out_of_results(client: Client, session_file: Path) -> None:
    completed = await _login(client)
    blob = json.dumps(completed)
    assert MOCK_TOKEN not in blob
    assert MOCK_LOCAL_KEY not in blob
    mode = session_file.stat().st_mode & 0o777
    assert mode == 0o600
    assert session_file.parent.stat().st_mode & 0o777 == 0o700
    stored = session_file.read_text(encoding="utf-8")
    assert MOCK_TOKEN in stored
    assert MOCK_LOCAL_KEY in stored

    calls = [
        ("roborock_auth_status", {}),
        ("list_devices", {}),
        ("get_status", {}),
        ("get_rooms", {}),
        ("set_fan_power", {"fan_power": "turbo"}),
        ("set_mop_mode", {"mop_mode": "high"}),
        ("start_clean", {"fan_power": "balanced", "mop_mode": "low"}),
        ("pause_clean", {}),
        ("resume_clean", {}),
        ("clean_rooms", {"rooms": ["Kitchen", "17"], "repeat": 2}),
        ("stop_clean", {}),
        ("return_to_dock", {}),
        ("get_status", {}),
        ("get_status", {}),
        ("find_me", {}),
        ("empty_dustbin", {}),
        ("wash_mop", {}),
        ("get_consumables", {}),
        ("get_clean_summary", {}),
        ("roborock_logout", {}),
        ("roborock_auth_status", {}),
    ]
    combined: list[str] = []
    for name, arguments in calls:
        result = await client.call_tool(name, arguments)
        combined.append(result_dump(result))
    text = "\n".join(combined)
    assert MOCK_TOKEN not in text
    assert MOCK_LOCAL_KEY not in text
    assert "local_key" not in text
    assert '"token"' not in text


def result_dump(result: object) -> str:
    content = getattr(result, "content", None)
    structured = getattr(result, "structured_content", None)
    return json.dumps({"content": [getattr(block, "text", "") for block in content or []], "structured": structured})


@mcp_session
async def test_single_vacuum_clean_cycle(client: Client) -> None:
    await _login(client)
    devices = as_payload(await client.call_tool("list_devices", {}))
    assert devices["count"] == 1
    vacuum = devices["devices"][0]
    assert vacuum == {
        "name": "Roborock Qrevo S",
        "device_id": "qrevo-s-001",
        "model": "roborock.vacuum.a104",
        "online": True,
        "protocol": "v1",
    }

    status = as_payload(await client.call_tool("get_status", {}))
    assert status["state"] == "charging"
    assert status["battery"] == 86
    assert status["error"] is None
    assert status["fan_power"] == "balanced"
    assert status["mop_mode"] == "medium"

    rooms = as_payload(await client.call_tool("get_rooms", {}))
    assert [room["name"] for room in rooms["rooms"]] == ["Kitchen", "Living Room", "Bedroom", "Hallway"]
    assert rooms["rooms"][0]["segment_id"] == 16

    consumables = as_payload(await client.call_tool("get_consumables", {}))["consumables"]
    assert consumables["filter"]["remaining_percent"] == 72.0
    assert consumables["main_brush"]["remaining_percent"] == 81.0
    assert consumables["side_brush"]["remaining_percent"] == 64.0
    assert consumables["sensors"]["remaining_percent"] == 55.0

    summary = as_payload(await client.call_tool("get_clean_summary", {}))
    assert summary["total_cleans"] == 128
    assert summary["total_area_m2"] == 8420.4
    assert summary["total_duration_hours"] == 96.5
    assert len(summary["recent_records"]) == 3

    started = as_payload(await client.call_tool("start_clean", {"fan_power": "quiet", "mop_mode": "high"}))
    assert started["status"] == "cleaning"
    assert started["fan_power"] == "quiet"
    running = as_payload(await client.call_tool("get_status", {}))
    assert running["state"] == "cleaning"
    assert running["fan_power"] == "quiet"
    assert running["mop_mode"] == "high"
    assert running["clean_area_m2"] == 4.0
    assert running["clean_time_seconds"] == 120
    assert running["battery"] == 85

    paused = as_payload(await client.call_tool("pause_clean", {}))
    assert paused["status"] == "paused"
    held = as_payload(await client.call_tool("get_status", {}))
    assert held["state"] == "paused"
    assert held["clean_area_m2"] == 4.0

    resumed = as_payload(await client.call_tool("resume_clean", {}))
    assert resumed["status"] == "cleaning"
    again = as_payload(await client.call_tool("get_status", {}))
    assert again["clean_area_m2"] == 8.0

    stopped = as_payload(await client.call_tool("stop_clean", {}))
    assert stopped["status"] == "idle"
    after_stop = as_payload(await client.call_tool("get_clean_summary", {}))
    assert after_stop["total_cleans"] == 129

    as_payload(await client.call_tool("start_clean", {}))
    returning = as_payload(await client.call_tool("return_to_dock", {}))
    assert returning["status"] == "returning"
    still_returning = as_payload(await client.call_tool("get_status", {}))
    assert still_returning["state"] == "returning"
    docked = as_payload(await client.call_tool("get_status", {}))
    assert docked["state"] == "charging"

    located = as_payload(await client.call_tool("find_me", {}))
    assert "locator" in located["message"]
    emptied = as_payload(await client.call_tool("empty_dustbin", {}))
    assert emptied["status"] == "emptying"
    settled = as_payload(await client.call_tool("get_status", {}))
    assert settled["state"] == "charging"
    washed = as_payload(await client.call_tool("wash_mop", {}))
    assert washed["status"] == "washing"
    settled_wash = as_payload(await client.call_tool("get_status", {}))
    assert settled_wash["state"] == "charging"

    room_clean = as_payload(await client.call_tool("clean_rooms", {"rooms": ["Kitchen", "Living Room"], "repeat": 2}))
    assert room_clean["repeat"] == 2
    assert [room["segment_id"] for room in room_clean["rooms"]] == [16, 17]
    progress = as_payload(await client.call_tool("get_status", {}))
    assert progress["state"] == "cleaning"
    assert progress["clean_area_m2"] == 16.0


@mcp_session
async def test_bad_room_bad_fan_and_actions_in_the_wrong_state(client: Client) -> None:
    await _login(client)
    assert "Attic" in as_error(await client.call_tool("clean_rooms", {"rooms": ["Attic"]}))
    assert "Kitchen" in as_error(await client.call_tool("clean_rooms", {"rooms": ["Attic"]}))
    assert "repeat" in as_error(await client.call_tool("clean_rooms", {"rooms": ["Kitchen"], "repeat": 4}))
    assert "fan power" in as_error(await client.call_tool("set_fan_power", {"fan_power": "ludicrous"})).lower()
    assert "nothing to pause" in as_error(await client.call_tool("pause_clean", {}))
    as_payload(await client.call_tool("start_clean", {}))
    assert "already cleaning" in as_error(await client.call_tool("start_clean", {}))
    assert "Return it to the dock" in as_error(await client.call_tool("empty_dustbin", {}))


@mcp_session
async def test_multiple_devices_and_unsupported_dock(client: Client, monkeypatch: pytest.MonkeyPatch) -> None:
    await _login(client)
    monkeypatch.setenv("ROBOROCK_MOCK_DEVICES", "2")
    reset_mock_state()
    listing = as_error(await client.call_tool("get_status", {}))
    assert "qrevo-s-001" in listing
    assert "s4-max-002" in listing
    assert "device_id" in listing

    chosen = as_payload(await client.call_tool("get_status", {"device_id": "s4-max-002"}))
    assert chosen["name"] == "Roborock S4 Max"
    assert chosen["state"] == "docked"

    empty = as_error(await client.call_tool("empty_dustbin", {"device_id": "s4-max-002"}))
    assert "not supported" in empty.lower()
    assert "S4 Max" in empty
    wash = as_error(await client.call_tool("wash_mop", {"device_id": "s4-max-002"}))
    assert "not supported" in wash.lower()
    mop = as_error(await client.call_tool("set_mop_mode", {"device_id": "s4-max-002", "mop_mode": "low"}))
    assert "not supported" in mop.lower()

    qrevo = as_payload(await client.call_tool("get_rooms", {"device_id": "qrevo-s-001"}))
    assert qrevo["rooms"][0]["name"] == "Kitchen"


@mcp_session
async def test_unsupported_protocol_is_an_error_not_a_crash(client: Client) -> None:
    await _login(client)
    get_mock_backend().add_device(
        MockVacuum(
            name="Mystery Bot",
            device_id="mystery-1",
            model="roborock.vacuum.other",
            protocol="b01-q10",
        )
    )
    message = as_error(await client.call_tool("get_status", {"device_id": "mystery-1"}))
    assert "b01-q10" in message
    assert "Only V1" in message
    listed = as_payload(await client.call_tool("list_devices", {}))
    assert any(device["protocol"] == "b01-q10" for device in listed["devices"])


@mcp_session
async def test_logout_requires_a_new_login(client: Client, session_file: Path) -> None:
    await _login(client)
    logged_out = as_payload(await client.call_tool("roborock_logout", {}))
    assert logged_out["status"] == "logged_out"
    assert not session_file.exists()
    assert "Not logged in" in as_error(await client.call_tool("get_status", {}))
    again = as_payload(await client.call_tool("roborock_logout", {}))
    assert "No saved session" in again["message"]


@mcp_session
async def test_mock_mode_does_not_construct_a_live_client(client: Client, monkeypatch: pytest.MonkeyPatch) -> None:
    def boom(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("live Roborock client was constructed")

    import roborock.devices.device_manager as device_manager
    import roborock.web_api as web_api

    monkeypatch.setattr(web_api, "RoborockApiClient", boom)
    monkeypatch.setattr(device_manager, "create_device_manager", boom)
    await _login(client)
    payload = as_payload(await client.call_tool("list_devices", {}))
    assert payload["devices"][0]["name"] == "Roborock Qrevo S"
    as_payload(await client.call_tool("start_clean", {}))


def test_entry_point_is_callable() -> None:
    from roborock_mcp.server import main

    assert callable(main)
    assert os.environ.get("ROBOROCK_MOCK") in {None, "1"}
    assert build_server().name == "roborock"
