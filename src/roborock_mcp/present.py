"""Assistant-facing payloads shared by the live and mock backends."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import asdict
from datetime import UTC, datetime
from typing import Any

from roborock_mcp.selection import DeviceRef, RoomRef


def device_listing_payload(devices: Sequence[DeviceRef]) -> dict[str, Any]:
    return {"count": len(devices), "devices": [asdict(device) for device in devices]}


def action_result(status: str, name: str, device_id: str, message: str, **details: Any) -> dict[str, Any]:
    """The result of a command: what state it leaves the vacuum in, and a sentence to relay."""
    return {"status": status, "name": name, "device_id": device_id, **details, "message": message}


def room_clean_result(name: str, device_id: str, rooms: Sequence[RoomRef], repeat: int) -> dict[str, Any]:
    names = ", ".join(room.name for room in rooms)
    passes = "1 pass" if repeat == 1 else f"{repeat} passes"
    return action_result(
        "cleaning",
        name,
        device_id,
        f"Cleaning {names} on {name}, {passes}.",
        rooms=[asdict(room) for room in rooms],
        repeat=repeat,
    )


def consumable_life(used_seconds: float | None, lifetime_seconds: float) -> dict[str, float] | None:
    if used_seconds is None or lifetime_seconds <= 0:
        return None
    remaining = max(lifetime_seconds - used_seconds, 0)
    return {
        "used_hours": round(used_seconds / 3600, 1),
        "remaining_hours": round(remaining / 3600, 1),
        "remaining_percent": round(100.0 * remaining / lifetime_seconds, 1),
    }


def clean_record(
    *, begin: int | None, duration_seconds: int | None, area_m2: float | None, complete: bool | None
) -> dict[str, Any]:
    started = datetime.fromtimestamp(begin, tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ") if begin else None
    return {
        "started_at": started,
        "duration_seconds": duration_seconds,
        "area_m2": area_m2,
        "complete": complete,
    }


def clean_summary_payload(
    *,
    name: str,
    device_id: str,
    total_cleans: int | None,
    total_area_m2: float | None,
    total_duration_seconds: int | None,
    dust_collection_count: int | None,
    recent_records: list[dict[str, Any]],
) -> dict[str, Any]:
    hours = round(total_duration_seconds / 3600, 1) if total_duration_seconds is not None else None
    return {
        "name": name,
        "device_id": device_id,
        "total_cleans": total_cleans,
        "total_area_m2": total_area_m2,
        "total_duration_seconds": total_duration_seconds,
        "total_duration_hours": hours,
        "dust_collection_count": dust_collection_count,
        "recent_records": recent_records,
    }


def _hardware_note(
    *,
    dock: str | None,
    clear_water_box: str | None,
    dirty_water_box: str | None,
    dock_error: str | None,
) -> str:
    """One sentence for dock and water-box conditions that the state name hides."""
    notes: list[str] = []
    if dock == "off peak waiting":
        notes.append("charging is paused until off-peak hours")
    if dock_error:
        notes.append(f"dock reports {dock_error}")
    if clear_water_box and clear_water_box != "okay":
        notes.append(f"clean water box is {clear_water_box}")
    if dirty_water_box and dirty_water_box != "okay":
        notes.append(f"dirty water box is {dirty_water_box}")
    if not notes:
        return ""
    sentence = "; ".join(notes)
    return " " + sentence[0].upper() + sentence[1:] + "."


def status_summary(
    *,
    name: str,
    state: str,
    battery: int | None,
    fan_power: str | None,
    mop_mode: str | None,
    error: str | None,
    clean_area_m2: float | None,
    clean_time_seconds: int | None,
    dock: str | None = None,
    clear_water_box: str | None = None,
    dirty_water_box: str | None = None,
    dock_error: str | None = None,
) -> str:
    battery_text = f"{battery}%" if battery is not None else "unknown battery"
    note = _hardware_note(
        dock=dock,
        clear_water_box=clear_water_box,
        dirty_water_box=dirty_water_box,
        dock_error=dock_error,
    )
    if state == "error":
        detail = error or "the vacuum reported an error"
        return f"{name} is in an error state ({detail}). Battery {battery_text}.{note}"
    extras: list[str] = []
    if fan_power:
        extras.append(f"fan {fan_power}")
    if mop_mode:
        extras.append(f"mop {mop_mode}")
    extra = f" ({', '.join(extras)})" if extras else ""
    progress = ""
    if state in {"cleaning", "paused"} and clean_area_m2 is not None and clean_time_seconds is not None:
        minutes = clean_time_seconds // 60
        progress = f" Current clean {clean_area_m2:g} m², {minutes} min."
    return f"{name} is {state} at {battery_text} battery{extra}.{progress}{note}"


def status_payload(
    *,
    name: str,
    device_id: str,
    model: str,
    online: bool | None,
    protocol: str,
    battery: int | None,
    state: str,
    error: str | None,
    fan_power: str | None,
    mop_mode: str | None,
    water_mode: str | None,
    mop_route: str | None,
    clean_area_m2: float | None,
    clean_time_seconds: int | None,
    dock: str | None = None,
    charging: bool | None = None,
    clear_water_box: str | None = None,
    dirty_water_box: str | None = None,
    dock_error: str | None = None,
) -> dict[str, Any]:
    return {
        "name": name,
        "device_id": device_id,
        "model": model,
        "online": online,
        "protocol": protocol,
        "battery": battery,
        "state": state,
        "error": error,
        "dock": dock,
        "charging": charging,
        "dock_error": dock_error,
        "fan_power": fan_power,
        "mop_mode": mop_mode,
        "water_mode": water_mode,
        "mop_route": mop_route,
        "clear_water_box": clear_water_box,
        "dirty_water_box": dirty_water_box,
        "clean_area_m2": clean_area_m2,
        "clean_time_seconds": clean_time_seconds,
        "summary": status_summary(
            name=name,
            state=state,
            battery=battery,
            fan_power=fan_power,
            mop_mode=mop_mode,
            error=error,
            clean_area_m2=clean_area_m2,
            clean_time_seconds=clean_time_seconds,
            dock=dock,
            clear_water_box=clear_water_box,
            dirty_water_box=dirty_water_box,
            dock_error=dock_error,
        ),
    }
