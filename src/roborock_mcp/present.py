"""Assistant-facing payloads shared by the live and mock backends."""

from __future__ import annotations

from typing import Any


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
) -> str:
    battery_text = f"{battery}%" if battery is not None else "unknown battery"
    if state == "error":
        detail = error or "the vacuum reported an error"
        return f"{name} is in an error state ({detail}). Battery {battery_text}."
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
    return f"{name} is {state} at {battery_text} battery{extra}.{progress}"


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
        "fan_power": fan_power,
        "mop_mode": mop_mode,
        "water_mode": water_mode,
        "mop_route": mop_route,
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
        ),
    }
