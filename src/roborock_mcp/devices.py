"""Live V1 control through python-roborock, and the backend switch for mock mode.

Device tools call :func:`get_backend`. Mock mode never constructs a Roborock client.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
from datetime import UTC, datetime
from typing import Any

from roborock_mcp.auth import Session, mock_enabled, require_session
from roborock_mcp.errors import RoborockMcpError, unsupported_feature, unsupported_protocol
from roborock_mcp.modes import (
    fan_name_for_code,
    parse_fan_power,
    parse_mop_mode,
    route_name_for_code,
    simplify_state,
    water_name_for_code,
)
from roborock_mcp.present import status_payload
from roborock_mcp.redact import install_log_safety, redact_text
from roborock_mcp.selection import DeviceRef, RoomRef, coerce_rooms, pick_device, resolve_rooms

_live: LiveBackend | None = None
_live_lock = asyncio.Lock()


def _safe(exc: BaseException) -> str:
    text = redact_text(str(exc)).strip()
    return text or exc.__class__.__name__


def _protocol(device: Any) -> str:
    if device.v1_properties is not None:
        return "v1"
    if getattr(device, "b01_q10_properties", None) is not None:
        return "b01-q10"
    if getattr(device, "b01_q7_properties", None) is not None:
        return "b01-q7"
    if getattr(device, "dyad", None) is not None or getattr(device, "zeo", None) is not None:
        return "a01"
    pv = getattr(device.device_info, "pv", None)
    return str(pv or "unknown")


def _reference(device: Any) -> DeviceRef:
    online = device.device_info.online
    return DeviceRef(
        device_id=device.duid,
        name=device.name,
        model=device.product.model,
        online=online if isinstance(online, bool) else None,
        protocol=_protocol(device),
    )


def _error_text(status: Any) -> str | None:
    code = getattr(status, "error_code", None)
    if code is None:
        return None
    name = getattr(code, "display_name", None) or getattr(code, "name", None)
    if name is None:
        return None
    text = str(name).replace("_", " ").strip()
    if text in {"none", "unknown", ""}:
        return None
    try:
        if int(code) in {0, -1}:
            return None
    except (TypeError, ValueError):
        pass
    return text


class LiveBackend:
    """One signed-in account. V1 vacuums are controlled; other protocols are listed only."""

    def __init__(self, session: Session) -> None:
        self._session = session
        self._fingerprint = _fingerprint(session)
        self._manager: Any = None
        self._connect_lock = asyncio.Lock()
        self._started: set[str] = set()
        self._jobs: dict[str, str] = {}

    def same_session(self, session: Session) -> bool:
        return self._fingerprint == _fingerprint(session)

    async def aclose(self) -> None:
        manager = self._manager
        self._manager = None
        self._started.clear()
        if manager is not None:
            await manager.close()

    async def _manager_ready(self) -> Any:
        if self._manager is not None:
            return self._manager
        async with self._connect_lock:
            if self._manager is None:
                self._manager = await self._connect()
        return self._manager

    async def _connect(self) -> Any:
        from roborock.data import UserData
        from roborock.devices.device_manager import UserParams, create_device_manager
        from roborock.exceptions import RoborockException

        try:
            user_data = UserData.from_dict(self._session.user_data)
        except Exception as exc:
            raise RoborockMcpError(
                "The saved session could not be read. Log out and sign in again with a fresh email code."
            ) from exc
        if user_data is None or user_data.rriot is None:
            raise RoborockMcpError(
                "The saved session is missing account data. Log out and sign in again with a fresh email code."
            )
        try:
            return await create_device_manager(
                UserParams(
                    username=self._session.email,
                    user_data=user_data,
                    base_url=self._session.base_url,
                )
            )
        except RoborockException as exc:
            raise RoborockMcpError(
                "Could not reach Roborock with the saved session. "
                "Log out and sign in again with a fresh email code. "
                f"({_safe(exc)})"
            ) from exc

    async def _devices(self) -> list[Any]:
        manager = await self._manager_ready()
        return list(await manager.get_devices())

    async def _pick(self, device_id: str | None) -> Any:
        devices = await self._devices()
        chosen = pick_device([_reference(device) for device in devices], device_id)
        for device in devices:
            if device.duid == chosen.device_id:
                return device
        raise RoborockMcpError(f"No vacuum with device_id {chosen.device_id}.")

    async def _v1(self, device: Any) -> Any:
        props = device.v1_properties
        if props is None:
            raise unsupported_protocol(device.name, _protocol(device), device.product.model)
        if device.duid not in self._started:
            from roborock.exceptions import RoborockException

            try:
                await props.start()
            except RoborockException as exc:
                raise RoborockMcpError(
                    f"Could not connect to {device.name}. It may be offline. ({_safe(exc)})"
                ) from exc
            self._started.add(device.duid)
        return props

    async def _send(self, props: Any, command: Any, params: Any = None) -> Any:
        from roborock.exceptions import RoborockException

        try:
            return await props.command.send(command, params=params)
        except RoborockException as exc:
            raise RoborockMcpError(f"The vacuum rejected that command. {_safe(exc)}".strip()) from exc

    async def list_devices(self) -> dict[str, Any]:
        devices = [_reference(device) for device in await self._devices()]
        return {
            "count": len(devices),
            "devices": [
                {
                    "name": device.name,
                    "device_id": device.device_id,
                    "model": device.model,
                    "online": device.online,
                    "protocol": device.protocol,
                }
                for device in devices
            ],
        }

    async def get_status(self, device_id: str | None) -> dict[str, Any]:
        from roborock.exceptions import RoborockException

        device = await self._pick(device_id)
        props = await self._v1(device)
        try:
            await props.status.refresh()
        except RoborockException as exc:
            raise RoborockMcpError(f"Could not read status from {device.name}. ({_safe(exc)})") from exc
        status = props.status
        battery = status.battery if isinstance(status.battery, int) else None
        detail = status.state_name
        state = simplify_state(detail, battery)
        error = _error_text(status)
        if state == "error" and error is None:
            error = "The vacuum reported an error."
        fan = _optional_name(lambda: status.fan_speed_name) or fan_name_for_code(status.fan_power)
        water = _optional_name(lambda: status.water_mode_name) or water_name_for_code(status.water_box_mode)
        route = _optional_name(lambda: status.mop_route_name) or route_name_for_code(status.mop_mode)
        area = status.square_meter_clean_area
        clean_time = status.clean_time if isinstance(status.clean_time, int) else None
        online = device.device_info.online
        return status_payload(
            name=device.name,
            device_id=device.duid,
            model=device.product.model,
            online=online if isinstance(online, bool) else None,
            protocol="v1",
            battery=battery,
            state=state,
            error=error,
            fan_power=fan,
            mop_mode=water or route,
            water_mode=water,
            mop_route=route,
            clean_area_m2=area,
            clean_time_seconds=clean_time,
        )

    async def get_rooms(self, device_id: str | None) -> dict[str, Any]:
        from roborock.exceptions import RoborockException

        device = await self._pick(device_id)
        props = await self._v1(device)
        try:
            await props.rooms.refresh()
        except RoborockException as exc:
            raise RoborockMcpError(f"Could not read the room map from {device.name}. ({_safe(exc)})") from exc
        rooms = [{"name": room.name, "segment_id": room.segment_id} for room in (props.rooms.rooms or [])]
        payload: dict[str, Any] = {"name": device.name, "device_id": device.duid, "rooms": rooms}
        if not rooms:
            payload["message"] = (
                f"{device.name} has no named rooms yet. Save a map in the Roborock app, then try again."
            )
        return payload

    async def _room_refs(self, device: Any, props: Any) -> list[RoomRef]:
        from roborock.exceptions import RoborockException

        try:
            await props.rooms.refresh()
        except RoborockException as exc:
            raise RoborockMcpError(f"Could not read the room map from {device.name}. ({_safe(exc)})") from exc
        return [RoomRef(name=room.name, segment_id=room.segment_id) for room in (props.rooms.rooms or [])]

    async def start_clean(
        self,
        device_id: str | None,
        fan_power: str | int | None,
        mop_mode: str | int | None,
    ) -> dict[str, Any]:
        from roborock import RoborockCommand

        device = await self._pick(device_id)
        props = await self._v1(device)
        if fan_power is not None and str(fan_power).strip():
            _name, code = parse_fan_power(fan_power)
            await self._send(props, RoborockCommand.SET_CUSTOM_MODE, [code])
        if mop_mode is not None and str(mop_mode).strip():
            await self._set_mop(props, device, mop_mode)
        await self._send(props, RoborockCommand.APP_START)
        self._jobs[device.duid] = "full"
        return {
            "status": "cleaning",
            "name": device.name,
            "device_id": device.duid,
            "message": f"Started a full clean on {device.name}.",
        }

    async def clean_rooms(
        self,
        device_id: str | None,
        rooms: list[str | int],
        repeat: int,
    ) -> dict[str, Any]:
        from roborock import RoborockCommand

        if repeat < 1 or repeat > 3:
            raise RoborockMcpError("repeat must be between 1 and 3.")
        device = await self._pick(device_id)
        props = await self._v1(device)
        chosen = resolve_rooms(await self._room_refs(device, props), rooms)
        await self._send(
            props,
            RoborockCommand.APP_SEGMENT_CLEAN,
            [{"segments": [room.segment_id for room in chosen], "repeat": repeat}],
        )
        self._jobs[device.duid] = "rooms"
        names = ", ".join(room.name for room in chosen)
        passes = "1 pass" if repeat == 1 else f"{repeat} passes"
        return {
            "status": "cleaning",
            "name": device.name,
            "device_id": device.duid,
            "rooms": [{"name": room.name, "segment_id": room.segment_id} for room in chosen],
            "repeat": repeat,
            "message": f"Cleaning {names} on {device.name}, {passes}.",
        }

    async def pause_clean(self, device_id: str | None) -> dict[str, Any]:
        from roborock import RoborockCommand

        device = await self._pick(device_id)
        props = await self._v1(device)
        await self._send(props, RoborockCommand.APP_PAUSE)
        return {
            "status": "paused",
            "name": device.name,
            "device_id": device.duid,
            "message": f"Paused {device.name}.",
        }

    async def resume_clean(self, device_id: str | None) -> dict[str, Any]:
        from roborock import RoborockCommand

        device = await self._pick(device_id)
        props = await self._v1(device)
        command = (
            RoborockCommand.RESUME_SEGMENT_CLEAN
            if self._jobs.get(device.duid) == "rooms"
            else RoborockCommand.APP_START
        )
        await self._send(props, command)
        return {
            "status": "cleaning",
            "name": device.name,
            "device_id": device.duid,
            "message": f"Resumed cleaning on {device.name}.",
        }

    async def stop_clean(self, device_id: str | None) -> dict[str, Any]:
        from roborock import RoborockCommand

        device = await self._pick(device_id)
        props = await self._v1(device)
        await self._send(props, RoborockCommand.APP_STOP)
        self._jobs.pop(device.duid, None)
        return {
            "status": "idle",
            "name": device.name,
            "device_id": device.duid,
            "message": f"Stopped {device.name}.",
        }

    async def return_to_dock(self, device_id: str | None) -> dict[str, Any]:
        from roborock import RoborockCommand

        device = await self._pick(device_id)
        props = await self._v1(device)
        await self._send(props, RoborockCommand.APP_CHARGE)
        self._jobs.pop(device.duid, None)
        return {
            "status": "returning",
            "name": device.name,
            "device_id": device.duid,
            "message": f"{device.name} is returning to the dock.",
        }

    async def find_me(self, device_id: str | None) -> dict[str, Any]:
        from roborock import RoborockCommand

        device = await self._pick(device_id)
        props = await self._v1(device)
        await self._send(props, RoborockCommand.FIND_ME)
        return {
            "status": "playing",
            "name": device.name,
            "device_id": device.duid,
            "message": f"Playing the locator sound on {device.name}.",
        }

    async def empty_dustbin(self, device_id: str | None) -> dict[str, Any]:
        device = await self._pick(device_id)
        props = await self._v1(device)
        trait = props.dust_collection
        if trait is None:
            raise unsupported_feature(
                "Emptying the dustbin",
                device.name,
                device.product.model,
                "This model or dock does not support dust collection.",
            )
        from roborock.exceptions import RoborockException

        try:
            await trait.start_dust_collection()
        except RoborockException as exc:
            raise RoborockMcpError(f"Could not empty the dustbin on {device.name}. {_safe(exc)}") from exc
        return {
            "status": "emptying",
            "name": device.name,
            "device_id": device.duid,
            "message": f"Emptying the dustbin on {device.name}.",
        }

    async def wash_mop(self, device_id: str | None) -> dict[str, Any]:
        device = await self._pick(device_id)
        props = await self._v1(device)
        trait = props.wash_towel_mode
        if trait is None:
            raise unsupported_feature(
                "Washing the mop",
                device.name,
                device.product.model,
                "This model or dock does not support mop washing.",
            )
        from roborock.exceptions import RoborockException

        try:
            await trait.start_wash()
        except RoborockException as exc:
            raise RoborockMcpError(f"Could not wash the mop on {device.name}. {_safe(exc)}") from exc
        return {
            "status": "washing",
            "name": device.name,
            "device_id": device.duid,
            "message": f"Washing the mop on {device.name}.",
        }

    async def get_consumables(self, device_id: str | None) -> dict[str, Any]:
        from roborock.const import (
            FILTER_REPLACE_TIME,
            MAIN_BRUSH_REPLACE_TIME,
            SENSOR_DIRTY_REPLACE_TIME,
            SIDE_BRUSH_REPLACE_TIME,
        )
        from roborock.exceptions import RoborockException

        device = await self._pick(device_id)
        props = await self._v1(device)
        try:
            await props.consumables.refresh()
        except RoborockException as exc:
            raise RoborockMcpError(f"Could not read consumables from {device.name}. ({_safe(exc)})") from exc
        consumable = props.consumables
        return {
            "name": device.name,
            "device_id": device.duid,
            "consumables": {
                "filter": _life(consumable.filter_work_time, FILTER_REPLACE_TIME),
                "main_brush": _life(consumable.main_brush_work_time, MAIN_BRUSH_REPLACE_TIME),
                "side_brush": _life(consumable.side_brush_work_time, SIDE_BRUSH_REPLACE_TIME),
                "sensors": _life(consumable.sensor_dirty_time, SENSOR_DIRTY_REPLACE_TIME),
            },
        }

    async def get_clean_summary(self, device_id: str | None) -> dict[str, Any]:
        from roborock.exceptions import RoborockException

        device = await self._pick(device_id)
        props = await self._v1(device)
        try:
            await props.clean_summary.refresh()
        except RoborockException as exc:
            raise RoborockMcpError(f"Could not read the clean summary from {device.name}. ({_safe(exc)})") from exc
        summary = props.clean_summary
        total_seconds = summary.clean_time if isinstance(summary.clean_time, int) else None
        area = summary.square_meter_clean_area
        recent = await self._recent_records(props, summary.records or [])
        payload: dict[str, Any] = {
            "name": device.name,
            "device_id": device.duid,
            "total_cleans": summary.clean_count,
            "total_area_m2": area,
            "total_duration_seconds": total_seconds,
            "total_duration_hours": round(total_seconds / 3600, 1) if total_seconds is not None else None,
            "dust_collection_count": summary.dust_collection_count,
            "recent_records": recent,
        }
        return payload

    async def _recent_records(self, props: Any, record_ids: list[Any]) -> list[dict[str, Any]]:
        from roborock.exceptions import RoborockException

        ids = [record_id for record_id in record_ids if isinstance(record_id, int)]
        recent: list[dict[str, Any]] = []
        for record_id in sorted(ids, reverse=True)[:5]:
            try:
                record = await props.clean_summary.get_clean_record(record_id)
            except RoborockException:
                recent.append({"record_id": record_id})
                continue
            started = None
            if record.begin:
                started = datetime.fromtimestamp(record.begin, tz=UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
            recent.append(
                {
                    "started_at": started,
                    "duration_seconds": record.duration,
                    "area_m2": record.square_meter_area,
                    "complete": bool(record.complete) if record.complete is not None else None,
                }
            )
        return recent

    async def set_fan_power(self, device_id: str | None, fan_power: str | int) -> dict[str, Any]:
        from roborock import RoborockCommand

        device = await self._pick(device_id)
        props = await self._v1(device)
        name, code = parse_fan_power(fan_power)
        await self._send(props, RoborockCommand.SET_CUSTOM_MODE, [code])
        return {
            "status": "ok",
            "name": device.name,
            "device_id": device.duid,
            "fan_power": name,
            "message": f"Set the fan on {device.name} to {name}.",
        }

    async def _set_mop(self, props: Any, device: Any, mop_mode: str | int) -> tuple[str, str]:
        from roborock import RoborockCommand

        name, code, kind = parse_mop_mode(mop_mode)
        command = RoborockCommand.SET_WATER_BOX_CUSTOM_MODE if kind == "water" else RoborockCommand.SET_MOP_MODE
        try:
            await self._send(props, command, [code])
        except RoborockMcpError as exc:
            raise RoborockMcpError(
                f"Could not set mop mode on {device.name} ({device.product.model}) to {name}. {exc}"
            ) from exc
        return name, kind

    async def set_mop_mode(self, device_id: str | None, mop_mode: str | int) -> dict[str, Any]:
        device = await self._pick(device_id)
        props = await self._v1(device)
        name, kind = await self._set_mop(props, device, mop_mode)
        label = "water intensity" if kind == "water" else "mop route"
        return {
            "status": "ok",
            "name": device.name,
            "device_id": device.duid,
            "mop_mode": name,
            "message": f"Set the {label} on {device.name} to {name}.",
        }


def _optional_name(reader: Any) -> str | None:
    try:
        value = reader()
    except Exception:
        return None
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _life(used_seconds: int | None, lifetime_seconds: int) -> dict[str, float] | None:
    if used_seconds is None or lifetime_seconds <= 0:
        return None
    remaining = max(lifetime_seconds - used_seconds, 0)
    return {
        "used_hours": round(used_seconds / 3600, 1),
        "remaining_hours": round(remaining / 3600, 1),
        "remaining_percent": round(100.0 * remaining / lifetime_seconds, 1),
    }


def _fingerprint(session: Session) -> str:
    raw = json.dumps(
        {"email": session.email, "base_url": session.base_url, "user_data": session.user_data},
        sort_keys=True,
        default=str,
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


async def shutdown_live() -> None:
    """Close the cached cloud session, if one is open."""
    global _live
    async with _live_lock:
        backend = _live
        _live = None
    if backend is not None:
        await backend.aclose()


async def get_live_backend(session: Session) -> LiveBackend:
    global _live
    async with _live_lock:
        if _live is None or not _live.same_session(session):
            if _live is not None:
                await _live.aclose()
            _live = LiveBackend(session)
        return _live


async def get_backend() -> Any:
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


def normalize_rooms(rooms: list[str | int] | str | int) -> list[str | int]:
    return coerce_rooms(rooms)
