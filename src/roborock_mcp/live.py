"""Live V1 control through python-roborock.

Imported only once a real session is in use. Importing the Roborock library takes
several hundred milliseconds, which mock mode and the MCP handshake should not pay.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import asdict
from typing import Any

from roborock import RoborockCommand, get_dock_state
from roborock.const import (
    FILTER_REPLACE_TIME,
    MAIN_BRUSH_REPLACE_TIME,
    SENSOR_DIRTY_REPLACE_TIME,
    SIDE_BRUSH_REPLACE_TIME,
)
from roborock.data import UserData
from roborock.devices import device_manager
from roborock.exceptions import RoborockException

from roborock_mcp.auth import Session
from roborock_mcp.errors import RoborockMcpError, unsupported_feature, unsupported_protocol
from roborock_mcp.modes import (
    fan_name_for_code,
    mode_given,
    parse_fan_power,
    parse_mop_mode,
    route_name_for_code,
    simplify_state,
    water_name_for_code,
)
from roborock_mcp.present import (
    action_result,
    clean_record,
    clean_summary_payload,
    consumable_life,
    device_listing_payload,
    room_clean_result,
    status_payload,
)
from roborock_mcp.redact import redact_text
from roborock_mcp.selection import DeviceRef, RoomRef, check_repeat, pick_device, resolve_rooms

_RECENT_RECORDS = 5


def _safe(exc: BaseException) -> str:
    text = redact_text(str(exc)).strip()
    return text or exc.__class__.__name__


@contextmanager
def _translate(message: str) -> Iterator[None]:
    """Turn a Roborock library failure into an error the assistant can relay."""
    try:
        yield
    except RoborockException as exc:
        raise RoborockMcpError(f"{message} ({_safe(exc)})") from exc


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


def _online(device: Any) -> bool | None:
    online = device.device_info.online
    return online if isinstance(online, bool) else None


def _reference(device: Any) -> DeviceRef:
    return DeviceRef(
        name=device.name,
        device_id=device.duid,
        model=device.product.model,
        online=_online(device),
        protocol=_protocol(device),
    )


def _result(device: Any, status: str, message: str, **details: Any) -> dict[str, Any]:
    return action_result(status, device.name, device.duid, message, **details)


def _enum_text(value: Any) -> str | None:
    """Readable label for a python-roborock enum. Raw integers are left unnamed."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int) and not hasattr(value, "display_name"):
        return None
    name = getattr(value, "display_name", None)
    if name is None:
        raw = getattr(value, "value", None)
        name = raw if isinstance(raw, str) else None
    if name is None:
        return None
    text = str(name).replace("_", " ").strip()
    return text or None


def _named(value: Any, *, ignore: frozenset[str]) -> str | None:
    text = _enum_text(value)
    if text is None or text in ignore:
        return None
    return text


def _error_text(status: Any) -> str | None:
    return _named(getattr(status, "error_code", None), ignore=frozenset({"none", "unknown"}))


def _dock_report(status: Any, battery: int | None) -> tuple[str | None, bool | None]:
    """Library dock state, and whether the battery is actively charging.

    ``StatusTrait.dock_state`` already applies off-peak charging. When that
    property is missing, fall back to ``get_dock_state`` from the state code.
    """
    dock = getattr(status, "dock_state", None)
    if dock is None and getattr(status, "state", None) is not None:
        dock = get_dock_state(
            state=status.state,
            battery=battery,
            charge_status=getattr(status, "charge_status", None),
            is_supported_valley_electricity=False,
        )
    text = _named(dock, ignore=frozenset({"unknown"}))
    if text is None:
        return None, None
    return text, text == "charging"


def _optional_name(reader: Callable[[], Any]) -> str | None:
    try:
        value = reader()
    except Exception:
        return None
    if value is None:
        return None
    text = str(value).strip()
    return text or None


class LiveBackend:
    """One signed-in account. V1 vacuums are controlled; other protocols are listed only."""

    def __init__(self, session: Session) -> None:
        self._session = session
        self._manager: Any = None
        self._connect_lock = asyncio.Lock()
        # Which kind of clean each vacuum last started, so resume sends the matching command.
        self._jobs: dict[str, str] = {}

    def same_session(self, session: Session) -> bool:
        return self._session == session

    async def aclose(self) -> None:
        manager, self._manager = self._manager, None
        if manager is not None:
            await manager.close()

    async def _manager_ready(self) -> Any:
        if self._manager is None:
            async with self._connect_lock:
                if self._manager is None:
                    self._manager = await self._connect()
        return self._manager

    async def _connect(self) -> Any:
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
        params = device_manager.UserParams(
            username=self._session.email,
            user_data=user_data,
            base_url=self._session.base_url,
        )
        with _translate(
            "Could not reach Roborock with the saved session. Log out and sign in again with a fresh email code."
        ):
            return await device_manager.create_device_manager(params)

    async def _devices(self) -> list[Any]:
        manager = await self._manager_ready()
        return list(await manager.get_devices())

    async def _target(self, device_id: str | None) -> tuple[Any, Any]:
        """Pick a vacuum and return it with its started V1 properties."""
        devices = await self._devices()
        chosen = pick_device([_reference(device) for device in devices], device_id)
        device = next(device for device in devices if device.duid == chosen.device_id)
        props = device.v1_properties
        if props is None:
            raise unsupported_protocol(device.name, chosen.protocol, device.product.model)
        # start() returns at once when the library has already started the properties on connect.
        with _translate(f"Could not connect to {device.name}. It may be offline."):
            await props.start()
        return device, props

    async def _send(self, props: Any, command: RoborockCommand, params: Any = None) -> Any:
        with _translate("The vacuum rejected that command."):
            return await props.command.send(command, params=params)

    async def _room_refs(self, device: Any, props: Any) -> list[RoomRef]:
        with _translate(f"Could not read the room map from {device.name}."):
            await props.rooms.refresh()
        return [RoomRef(name=room.name, segment_id=room.segment_id) for room in (props.rooms.rooms or [])]

    async def list_devices(self) -> dict[str, Any]:
        return device_listing_payload([_reference(device) for device in await self._devices()])

    async def get_status(self, device_id: str | None) -> dict[str, Any]:
        device, props = await self._target(device_id)
        with _translate(f"Could not read status from {device.name}."):
            await props.status.refresh()
        status = props.status
        battery = status.battery if isinstance(status.battery, int) else None
        state = simplify_state(status.state_name, battery)
        error = _error_text(status)
        if state == "error" and error is None:
            error = "The vacuum reported an error."
        water = _optional_name(lambda: status.water_mode_name) or water_name_for_code(status.water_box_mode)
        route = _optional_name(lambda: status.mop_route_name) or route_name_for_code(status.mop_mode)
        dock, charging = _dock_report(status, battery)
        # Water-box labels come from the library enums on StatusV2. The raw
        # water_box_status integer is not named there, so it is not translated.
        return status_payload(
            name=device.name,
            device_id=device.duid,
            model=device.product.model,
            online=_online(device),
            protocol="v1",
            battery=battery,
            state=state,
            error=error,
            fan_power=_optional_name(lambda: status.fan_speed_name) or fan_name_for_code(status.fan_power),
            mop_mode=water or route,
            water_mode=water,
            mop_route=route,
            clean_area_m2=status.square_meter_clean_area,
            clean_time_seconds=status.clean_time if isinstance(status.clean_time, int) else None,
            dock=dock,
            charging=charging,
            clear_water_box=_named(getattr(status, "clear_water_box_status", None), ignore=frozenset()),
            dirty_water_box=_named(getattr(status, "dirty_water_box_status", None), ignore=frozenset()),
            dock_error=_named(getattr(status, "dock_error_status", None), ignore=frozenset({"ok", "unknown", "none"})),
        )

    async def get_rooms(self, device_id: str | None) -> dict[str, Any]:
        device, props = await self._target(device_id)
        rooms = await self._room_refs(device, props)
        payload: dict[str, Any] = {
            "name": device.name,
            "device_id": device.duid,
            "rooms": [asdict(room) for room in rooms],
        }
        if not rooms:
            payload["message"] = (
                f"{device.name} has no named rooms yet. Save a map in the Roborock app, then try again."
            )
        return payload

    async def start_clean(
        self,
        device_id: str | None,
        fan_power: str | int | None,
        mop_mode: str | int | None,
    ) -> dict[str, Any]:
        device, props = await self._target(device_id)
        if mode_given(fan_power):
            _name, code = parse_fan_power(fan_power)
            await self._send(props, RoborockCommand.SET_CUSTOM_MODE, [code])
        if mode_given(mop_mode):
            await self._set_mop(props, device, mop_mode)
        await self._send(props, RoborockCommand.APP_START)
        self._jobs[device.duid] = "full"
        return _result(device, "cleaning", f"Started a full clean on {device.name}.")

    async def clean_rooms(
        self,
        device_id: str | None,
        rooms: list[str | int],
        repeat: int,
    ) -> dict[str, Any]:
        check_repeat(repeat)
        device, props = await self._target(device_id)
        chosen = resolve_rooms(await self._room_refs(device, props), rooms)
        await self._send(
            props,
            RoborockCommand.APP_SEGMENT_CLEAN,
            [{"segments": [room.segment_id for room in chosen], "repeat": repeat}],
        )
        self._jobs[device.duid] = "rooms"
        return room_clean_result(device.name, device.duid, chosen, repeat)

    async def pause_clean(self, device_id: str | None) -> dict[str, Any]:
        device, props = await self._target(device_id)
        await self._send(props, RoborockCommand.APP_PAUSE)
        return _result(device, "paused", f"Paused {device.name}.")

    async def resume_clean(self, device_id: str | None) -> dict[str, Any]:
        device, props = await self._target(device_id)
        resumes_rooms = self._jobs.get(device.duid) == "rooms"
        await self._send(props, RoborockCommand.RESUME_SEGMENT_CLEAN if resumes_rooms else RoborockCommand.APP_START)
        return _result(device, "cleaning", f"Resumed cleaning on {device.name}.")

    async def stop_clean(self, device_id: str | None) -> dict[str, Any]:
        device, props = await self._target(device_id)
        await self._send(props, RoborockCommand.APP_STOP)
        self._jobs.pop(device.duid, None)
        return _result(device, "idle", f"Stopped {device.name}.")

    async def return_to_dock(self, device_id: str | None) -> dict[str, Any]:
        device, props = await self._target(device_id)
        await self._send(props, RoborockCommand.APP_CHARGE)
        self._jobs.pop(device.duid, None)
        return _result(device, "returning", f"{device.name} is returning to the dock.")

    async def find_me(self, device_id: str | None) -> dict[str, Any]:
        device, props = await self._target(device_id)
        await self._send(props, RoborockCommand.FIND_ME)
        return _result(device, "playing", f"Playing the locator sound on {device.name}.")

    async def empty_dustbin(self, device_id: str | None) -> dict[str, Any]:
        device, props = await self._target(device_id)
        trait = props.dust_collection
        if trait is None:
            raise unsupported_feature(
                "Emptying the dustbin",
                device.name,
                device.product.model,
                "This model or dock does not support dust collection.",
            )
        with _translate(f"Could not empty the dustbin on {device.name}."):
            await trait.start_dust_collection()
        return _result(device, "emptying", f"Emptying the dustbin on {device.name}.")

    async def wash_mop(self, device_id: str | None) -> dict[str, Any]:
        device, props = await self._target(device_id)
        trait = props.wash_towel_mode
        if trait is None:
            raise unsupported_feature(
                "Washing the mop",
                device.name,
                device.product.model,
                "This model or dock does not support mop washing.",
            )
        with _translate(f"Could not wash the mop on {device.name}."):
            await trait.start_wash()
        return _result(device, "washing", f"Washing the mop on {device.name}.")

    async def get_consumables(self, device_id: str | None) -> dict[str, Any]:
        device, props = await self._target(device_id)
        with _translate(f"Could not read consumables from {device.name}."):
            await props.consumables.refresh()
        consumable = props.consumables
        return {
            "name": device.name,
            "device_id": device.duid,
            "consumables": {
                "filter": consumable_life(consumable.filter_work_time, FILTER_REPLACE_TIME),
                "main_brush": consumable_life(consumable.main_brush_work_time, MAIN_BRUSH_REPLACE_TIME),
                "side_brush": consumable_life(consumable.side_brush_work_time, SIDE_BRUSH_REPLACE_TIME),
                "sensors": consumable_life(consumable.sensor_dirty_time, SENSOR_DIRTY_REPLACE_TIME),
            },
        }

    async def get_clean_summary(self, device_id: str | None) -> dict[str, Any]:
        device, props = await self._target(device_id)
        with _translate(f"Could not read the clean summary from {device.name}."):
            await props.clean_summary.refresh()
        summary = props.clean_summary
        return clean_summary_payload(
            name=device.name,
            device_id=device.duid,
            total_cleans=summary.clean_count,
            total_area_m2=summary.square_meter_clean_area,
            total_duration_seconds=summary.clean_time if isinstance(summary.clean_time, int) else None,
            dust_collection_count=summary.dust_collection_count,
            recent_records=await self._recent_records(summary),
        )

    async def _recent_records(self, summary: Any) -> list[dict[str, Any]]:
        """Fetch the newest few clean records concurrently, newest first."""
        ids = sorted((rid for rid in summary.records or [] if isinstance(rid, int)), reverse=True)[:_RECENT_RECORDS]

        async def fetch(record_id: int) -> dict[str, Any]:
            # refresh() has already fetched the newest record.
            record = summary.last_clean_record if record_id == ids[0] else None
            if record is None:
                try:
                    record = await summary.get_clean_record(record_id)
                except RoborockException:
                    return {"record_id": record_id}
            return clean_record(
                begin=record.begin,
                duration_seconds=record.duration,
                area_m2=record.square_meter_area,
                complete=bool(record.complete) if record.complete is not None else None,
            )

        return list(await asyncio.gather(*(fetch(record_id) for record_id in ids)))

    async def set_fan_power(self, device_id: str | None, fan_power: str | int) -> dict[str, Any]:
        device, props = await self._target(device_id)
        name, code = parse_fan_power(fan_power)
        await self._send(props, RoborockCommand.SET_CUSTOM_MODE, [code])
        return _result(device, "ok", f"Set the fan on {device.name} to {name}.", fan_power=name)

    async def _set_mop(self, props: Any, device: Any, mop_mode: str | int) -> tuple[str, str]:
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
        device, props = await self._target(device_id)
        name, kind = await self._set_mop(props, device, mop_mode)
        label = "water intensity" if kind == "water" else "mop route"
        return _result(device, "ok", f"Set the {label} on {device.name} to {name}.", mop_mode=name)
