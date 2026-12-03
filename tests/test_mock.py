"""Stateful in-memory vacuum. These tests never open a Roborock connection."""

from __future__ import annotations

from pathlib import Path

import pytest

from roborock_mcp.auth import MOCK_LOGIN_CODE, complete_login, request_login_code, reset_pending
from roborock_mcp.devices import get_backend
from roborock_mcp.errors import RoborockMcpError
from roborock_mcp.mock import MockVacuum, get_mock_backend, reset_mock_state


def _home(monkeypatch: pytest.MonkeyPatch, devices: str | None = None):
    monkeypatch.setenv("ROBOROCK_MOCK", "1")
    if devices is None:
        monkeypatch.delenv("ROBOROCK_MOCK_DEVICES", raising=False)
    else:
        monkeypatch.setenv("ROBOROCK_MOCK_DEVICES", devices)
    return reset_mock_state()


async def test_qrevo_s_home_matches_the_reviewer_fixture(monkeypatch: pytest.MonkeyPatch) -> None:
    backend = _home(monkeypatch)
    listed = await backend.list_devices()
    device = listed["devices"][0]
    assert listed["count"] == 1
    assert device == {
        "name": "Roborock Qrevo S",
        "device_id": "qrevo-s-001",
        "model": "roborock.vacuum.a104",
        "online": True,
        "protocol": "v1",
    }

    status = await backend.get_status(None)
    assert status["state"] == "charging"
    assert status["battery"] == 86
    assert status["fan_power"] == "balanced"
    assert status["water_mode"] == "medium"

    rooms = await backend.get_rooms(None)
    assert [(room["name"], room["segment_id"]) for room in rooms["rooms"]] == [
        ("Kitchen", 16),
        ("Living Room", 17),
        ("Bedroom", 18),
        ("Hallway", 19),
    ]

    consumables = (await backend.get_consumables(None))["consumables"]
    assert consumables["filter"]["remaining_percent"] == 72
    assert consumables["main_brush"]["remaining_percent"] == 81
    assert consumables["side_brush"]["remaining_percent"] == 64
    assert consumables["sensors"]["remaining_percent"] == 55

    summary = await backend.get_clean_summary(None)
    assert summary["total_cleans"] == 128
    assert summary["total_area_m2"] == 8420.4
    assert summary["total_duration_hours"] == 96.5
    assert len(summary["recent_records"]) == 3


async def test_clean_pause_resume_dock_and_room_transitions(monkeypatch: pytest.MonkeyPatch) -> None:
    backend = _home(monkeypatch)
    started = await backend.start_clean(None, "quiet", "high")
    assert started["status"] == "cleaning"
    assert started["fan_power"] == "quiet"

    running = await backend.get_status(None)
    assert running["state"] == "cleaning"
    assert running["clean_area_m2"] == 4.0
    assert running["clean_time_seconds"] == 120
    assert running["battery"] == 85

    await backend.pause_clean(None)
    held = await backend.get_status(None)
    assert held["state"] == "paused"
    assert held["clean_area_m2"] == 4.0

    await backend.resume_clean(None)
    resumed = await backend.get_status(None)
    assert resumed["state"] == "cleaning"
    assert resumed["clean_area_m2"] == 8.0

    stopped = await backend.stop_clean(None)
    assert stopped["status"] == "idle"
    assert (await backend.get_clean_summary(None))["total_cleans"] == 129

    assert (await backend.return_to_dock(None))["status"] == "returning"
    assert (await backend.get_status(None))["state"] == "returning"
    assert (await backend.get_status(None))["state"] == "charging"

    rooms = await backend.clean_rooms(None, ["Kitchen", "Living Room"], 2)
    assert rooms["repeat"] == 2
    assert [room["segment_id"] for room in rooms["rooms"]] == [16, 17]
    assert (await backend.get_status(None))["clean_area_m2"] == 16.0

    located = await backend.find_me(None)
    assert "locator" in located["message"]


async def test_bad_room_and_actions_in_the_wrong_state(monkeypatch: pytest.MonkeyPatch) -> None:
    backend = _home(monkeypatch)
    with pytest.raises(RoborockMcpError, match="Attic"):
        await backend.clean_rooms(None, ["Attic"], 1)
    with pytest.raises(RoborockMcpError, match="between 1 and 3"):
        await backend.clean_rooms(None, ["Kitchen"], 4)
    with pytest.raises(RoborockMcpError, match="ludicrous"):
        await backend.set_fan_power(None, "ludicrous")
    with pytest.raises(RoborockMcpError, match="nothing to pause"):
        await backend.pause_clean(None)

    await backend.start_clean(None, None, None)
    with pytest.raises(RoborockMcpError, match="already cleaning"):
        await backend.start_clean(None, None, None)
    with pytest.raises(RoborockMcpError, match="Return it to the dock"):
        await backend.empty_dustbin(None)


async def test_second_device_has_no_mop_or_dock_features(monkeypatch: pytest.MonkeyPatch) -> None:
    backend = _home(monkeypatch, "2")
    listed = await backend.list_devices()
    assert [device["device_id"] for device in listed["devices"]] == ["qrevo-s-001", "s4-max-002"]
    with pytest.raises(RoborockMcpError, match="device_id"):
        await backend.get_status(None)

    status = await backend.get_status("s4-max-002")
    assert status["name"] == "Roborock S4 Max"
    assert status["state"] == "docked"
    assert status["battery"] == 100

    with pytest.raises(RoborockMcpError, match="not supported"):
        await backend.empty_dustbin("s4-max-002")
    with pytest.raises(RoborockMcpError, match="not supported"):
        await backend.wash_mop("s4-max-002")
    with pytest.raises(RoborockMcpError, match="not supported"):
        await backend.set_mop_mode("s4-max-002", "low")

    qrevo = await backend.get_rooms("qrevo-s-001")
    assert qrevo["rooms"][0]["name"] == "Kitchen"


async def test_non_v1_device_is_listed_and_refuses_control(monkeypatch: pytest.MonkeyPatch) -> None:
    backend = _home(monkeypatch)
    get_mock_backend().add_device(
        MockVacuum(
            name="Mystery",
            device_id="mystery-1",
            model="roborock.vacuum.mystery",
            protocol="b01-q10",
        )
    )
    listed = await backend.list_devices()
    assert listed["devices"][-1]["protocol"] == "b01-q10"
    with pytest.raises(RoborockMcpError, match="Only V1"):
        await backend.get_status("mystery-1")


async def test_mock_backend_makes_no_live_client_calls(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert MOCK_LOGIN_CODE == "424242"
    monkeypatch.setenv("ROBOROCK_MOCK", "1")
    monkeypatch.setenv("ROBOROCK_SESSION_PATH", str(tmp_path / "session.json"))
    monkeypatch.delenv("ROBOROCK_MOCK_DEVICES", raising=False)
    reset_pending()
    reset_mock_state()

    def boom(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("live Roborock client was constructed")

    import roborock.devices.device_manager as device_manager
    import roborock.web_api as web_api

    monkeypatch.setattr(web_api, "RoborockApiClient", boom)
    monkeypatch.setattr(device_manager, "create_device_manager", boom)

    await request_login_code("reviewer@example.com")
    await complete_login("reviewer@example.com", MOCK_LOGIN_CODE)
    backend = await get_backend()
    devices = await backend.list_devices()
    assert devices["devices"][0]["name"] == "Roborock Qrevo S"
    await backend.start_clean(None, None, None)
