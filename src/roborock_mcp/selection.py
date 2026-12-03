"""Pick one vacuum, and map room names or segment ids onto rooms."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from roborock_mcp.errors import RoborockMcpError


@dataclass(frozen=True)
class DeviceRef:
    name: str
    device_id: str
    model: str
    online: bool | None
    protocol: str


@dataclass(frozen=True)
class RoomRef:
    name: str
    segment_id: int


def device_listing(devices: Sequence[DeviceRef]) -> str:
    parts = [
        f"{device.name} (device_id={device.device_id}, model={device.model}, protocol={device.protocol})"
        for device in devices
    ]
    return "Available vacuums: " + "; ".join(parts) + "."


def pick_device(devices: Sequence[DeviceRef], device_id: str | None) -> DeviceRef:
    """Use the only vacuum, or the requested id. Ask for an id when there are several."""
    if not devices:
        raise RoborockMcpError("No vacuums were found on this account.")
    requested = device_id.strip() if isinstance(device_id, str) else None
    if requested:
        for device in devices:
            if device.device_id == requested:
                return device
        raise RoborockMcpError(f"No vacuum with device_id {requested}. {device_listing(devices)}")
    if len(devices) == 1:
        return devices[0]
    raise RoborockMcpError("This account has more than one vacuum. Pass device_id. " + device_listing(devices))


def check_repeat(repeat: int) -> None:
    if not 1 <= repeat <= 3:
        raise RoborockMcpError("repeat must be between 1 and 3.")


def coerce_rooms(rooms: list[str | int] | str | int) -> list[str | int]:
    if isinstance(rooms, (str, int)):
        return [rooms]
    return list(rooms)


def resolve_rooms(rooms: Sequence[RoomRef], requested: Sequence[str | int]) -> list[RoomRef]:
    """Match each request to a room by name (case-insensitive) or numeric segment id."""
    if not requested:
        raise RoborockMcpError("Pass at least one room name or segment id.")
    if not rooms:
        raise RoborockMcpError(
            "This vacuum has no named rooms yet. Open the Roborock app and save a map, then try again."
        )
    known = ", ".join(f"{room.name} ({room.segment_id})" for room in rooms)
    chosen: list[RoomRef] = []
    for item in requested:
        if isinstance(item, int) or (isinstance(item, str) and item.strip().isdigit()):
            segment_id = int(item)
            match = next((room for room in rooms if room.segment_id == segment_id), None)
            if match is None:
                raise RoborockMcpError(f"No room with segment id {segment_id}. Known rooms: {known}.")
            chosen.append(match)
            continue
        if not isinstance(item, str) or not item.strip():
            raise RoborockMcpError(f"Room {item!r} is not a name or segment id. Known rooms: {known}.")
        key = " ".join(item.lower().split())
        match = next((room for room in rooms if " ".join(room.name.lower().split()) == key), None)
        if match is None:
            raise RoborockMcpError(f"No room named '{item}'. Known rooms: {known}.")
        chosen.append(match)
    return chosen
