"""Device and room resolution, independent of the MCP transport."""

from __future__ import annotations

import pytest

from roborock_mcp.errors import RoborockMcpError
from roborock_mcp.selection import DeviceRef, RoomRef, pick_device, resolve_rooms


def _device(device_id: str, name: str) -> DeviceRef:
    return DeviceRef(
        device_id=device_id,
        name=name,
        model="roborock.vacuum.a104",
        online=True,
        protocol="v1",
    )


def test_single_device_is_used_when_id_is_omitted() -> None:
    only = _device("qrevo-s-001", "Roborock Qrevo S")
    assert pick_device([only], None) == only
    assert pick_device([only], "  ") == only


def test_multiple_devices_require_an_id() -> None:
    devices = [_device("qrevo-s-001", "Roborock Qrevo S"), _device("s4-max-002", "Roborock S4 Max")]
    with pytest.raises(RoborockMcpError, match="device_id") as exc:
        pick_device(devices, None)
    message = str(exc.value)
    assert "qrevo-s-001" in message
    assert "s4-max-002" in message
    assert pick_device(devices, "s4-max-002").name == "Roborock S4 Max"


def test_unknown_device_id_lists_the_account() -> None:
    with pytest.raises(RoborockMcpError, match="missing"):
        pick_device([_device("qrevo-s-001", "Roborock Qrevo S")], "missing")


def test_room_names_and_segment_ids() -> None:
    rooms = [RoomRef("Kitchen", 16), RoomRef("Living Room", 17)]
    chosen = resolve_rooms(rooms, ["kitchen", 17])
    assert [room.segment_id for room in chosen] == [16, 17]
    with pytest.raises(RoborockMcpError, match="Attic"):
        resolve_rooms(rooms, ["Attic"])
