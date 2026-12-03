"""In-memory Roborock home used when ROBOROCK_MOCK=1.

Nothing in this module opens a socket. State changes are deterministic so tests
and marketplace reviewers can walk a clean, pause, dock, and room clean.
"""

from __future__ import annotations

import os
from dataclasses import asdict, dataclass, field
from typing import Any

from roborock_mcp.errors import RoborockMcpError, unsupported_feature, unsupported_protocol
from roborock_mcp.modes import mode_given, parse_fan_power, parse_mop_mode
from roborock_mcp.present import (
    action_result,
    clean_record,
    clean_summary_payload,
    consumable_life,
    device_listing_payload,
    room_clean_result,
    status_payload,
)
from roborock_mcp.selection import DeviceRef, RoomRef, check_repeat, pick_device, resolve_rooms

# Roborock recommended lifetimes, in hours (python-roborock const, converted).
FILTER_HOURS = 150
MAIN_BRUSH_HOURS = 300
SIDE_BRUSH_HOURS = 200
SENSOR_HOURS = 30

_STATUS_STEP_SECONDS = 120
_STATUS_STEP_M2 = 4.0


def _life(used_hours: float, lifetime_hours: int) -> dict[str, float] | None:
    return consumable_life(used_hours * 3600, lifetime_hours * 3600)


@dataclass
class _Record:
    begin: int
    duration_seconds: int
    area_m2: float
    complete: bool

    def as_dict(self) -> dict[str, Any]:
        return clean_record(
            begin=self.begin,
            duration_seconds=self.duration_seconds,
            area_m2=self.area_m2,
            complete=self.complete,
        )


@dataclass
class MockVacuum:
    name: str
    device_id: str
    model: str
    protocol: str = "v1"
    online: bool = True
    supports_mop: bool = True
    supports_empty: bool = True
    supports_wash: bool = True
    rooms: list[RoomRef] = field(default_factory=list)
    battery: int = 86
    state: str = "charging"
    error: str | None = None
    fan_power: str = "balanced"
    water_mode: str | None = "medium"
    mop_route: str | None = "standard"
    clear_water_box: str | None = "okay"
    dirty_water_box: str | None = "okay"
    dock_error: str | None = None
    clean_area_m2: float = 0.0
    clean_time_seconds: int = 0
    total_cleans: int = 128
    total_area_m2: float = 8420.4
    total_duration_seconds: int = 347_400
    dust_collection_count: int = 40
    filter_used_hours: float = 42.0
    main_brush_used_hours: float = 57.0
    side_brush_used_hours: float = 72.0
    sensor_used_hours: float = 13.5
    records: list[_Record] = field(default_factory=list)
    _job: str | None = None
    _active_rooms: list[RoomRef] | None = None
    _repeat: int = 1
    _return_ticks: int = 0
    locator_playing: bool = False

    def reference(self) -> DeviceRef:
        return DeviceRef(
            name=self.name,
            device_id=self.device_id,
            model=self.model,
            online=self.online,
            protocol=self.protocol,
        )

    def _require_controllable(self) -> None:
        if self.protocol != "v1":
            raise unsupported_protocol(self.name, self.protocol, self.model)

    def _result(self, status: str, message: str, **details: Any) -> dict[str, Any]:
        return action_result(status, self.name, self.device_id, message, **details)

    def _record_job(self, *, complete: bool) -> None:
        if self._job is None:
            return
        self.total_cleans += 1
        self.total_area_m2 = round(self.total_area_m2 + self.clean_area_m2, 1)
        self.total_duration_seconds += self.clean_time_seconds
        self.records.insert(
            0,
            _Record(
                begin=1_730_419_200 - len(self.records),
                duration_seconds=self.clean_time_seconds,
                area_m2=self.clean_area_m2,
                complete=complete,
            ),
        )
        self.records = self.records[:8]
        self._job = None
        self._active_rooms = None
        self._repeat = 1
        self.clean_area_m2 = 0.0
        self.clean_time_seconds = 0

    def _advance_clean(self) -> None:
        units = len(self._active_rooms) if self._active_rooms else 1
        self.clean_area_m2 = round(self.clean_area_m2 + _STATUS_STEP_M2 * self._repeat * units, 1)
        self.clean_time_seconds += _STATUS_STEP_SECONDS
        self.battery = max(5, self.battery - 1)

    def _settle_transient(self) -> None:
        if self.state == "returning":
            self._return_ticks += 1
            if self._return_ticks >= 2:
                self.state = "docked" if self.battery >= 100 else "charging"
                self._return_ticks = 0
        elif self.state in {"emptying", "washing"}:
            self.state = "docked" if self.battery >= 100 else "charging"

    def _dock_view(self) -> tuple[str, bool]:
        """Same dock names ``get_dock_state`` returns for this simplified state."""
        if self.state == "emptying":
            return "dusting", False
        if self.state == "returning":
            return "returning", False
        if self.state == "docked" or (self.state == "charging" and self.battery >= 100):
            return "full", False
        if self.state == "charging":
            return "charging", True
        return "idle", False

    def status(self) -> dict[str, Any]:
        self._require_controllable()
        if self.state == "cleaning":
            self._advance_clean()
        else:
            self._settle_transient()
        dock, charging = self._dock_view()
        has_water_box = self.supports_mop
        return status_payload(
            name=self.name,
            device_id=self.device_id,
            model=self.model,
            online=self.online,
            protocol=self.protocol,
            battery=self.battery,
            state=self.state,
            error=self.error,
            fan_power=self.fan_power,
            mop_mode=self.water_mode or self.mop_route,
            water_mode=self.water_mode,
            mop_route=self.mop_route,
            clean_area_m2=self.clean_area_m2,
            clean_time_seconds=self.clean_time_seconds,
            dock=dock,
            charging=charging,
            clear_water_box=self.clear_water_box if has_water_box else None,
            dirty_water_box=self.dirty_water_box if has_water_box else None,
            dock_error=self.dock_error,
        )

    def rooms_payload(self) -> dict[str, Any]:
        self._require_controllable()
        return {
            "name": self.name,
            "device_id": self.device_id,
            "rooms": [asdict(room) for room in self.rooms],
        }

    def _begin_clean(self, job: str, rooms: list[RoomRef] | None, repeat: int) -> None:
        self._require_controllable()
        if self.battery < 10:
            raise RoborockMcpError(f"{self.name} battery is {self.battery}%. Charge it before starting a clean.")
        if self.state == "cleaning":
            raise RoborockMcpError(
                f"{self.name} is already cleaning. Pause it, stop it, or send it back to the dock first."
            )
        if self.state == "paused":
            raise RoborockMcpError(
                f"{self.name} is paused. Resume the current clean or stop it before starting another."
            )
        if self.state == "error":
            raise RoborockMcpError(
                f"{self.name} is reporting an error"
                + (f" ({self.error})" if self.error else "")
                + ". Clear it on the robot before starting a clean."
            )
        self._record_job(complete=False)
        self.state = "cleaning"
        self.error = None
        self._job = job
        self._active_rooms = rooms
        self._repeat = repeat
        self.clean_area_m2 = 0.0
        self.clean_time_seconds = 0
        self.locator_playing = False

    def start_clean(self, fan_power: str | int | None, mop_mode: str | int | None) -> dict[str, Any]:
        self._require_controllable()
        # Validate both settings before the clean starts, so a bad value changes nothing.
        fan_name = parse_fan_power(fan_power)[0] if mode_given(fan_power) else None
        mop_change = self._parse_mop(mop_mode) if mode_given(mop_mode) else None
        self._begin_clean("full", None, 1)
        if fan_name is not None:
            self.fan_power = fan_name
        if mop_change is not None:
            self._set_mop(*mop_change)
        return self._result(
            "cleaning",
            f"Started a full clean on {self.name}.",
            fan_power=self.fan_power,
            mop_mode=self.water_mode or self.mop_route,
        )

    def clean_rooms(self, rooms: list[str | int], repeat: int) -> dict[str, Any]:
        self._require_controllable()
        check_repeat(repeat)
        chosen = resolve_rooms(self.rooms, rooms)
        self._begin_clean("rooms", chosen, repeat)
        return room_clean_result(self.name, self.device_id, chosen, repeat)

    def pause_clean(self) -> dict[str, Any]:
        self._require_controllable()
        if self.state != "cleaning":
            raise RoborockMcpError(f"{self.name} is {self.state}, so there is nothing to pause.")
        self.state = "paused"
        return self._result("paused", f"Paused {self.name}.")

    def resume_clean(self) -> dict[str, Any]:
        self._require_controllable()
        if self.state != "paused":
            raise RoborockMcpError(f"{self.name} is {self.state}, not paused, so it cannot resume.")
        self.state = "cleaning"
        return self._result("cleaning", f"Resumed cleaning on {self.name}.")

    def stop_clean(self) -> dict[str, Any]:
        self._require_controllable()
        if self.state not in {"cleaning", "paused"}:
            raise RoborockMcpError(f"{self.name} is {self.state}, so there is no clean to stop.")
        self._record_job(complete=False)
        self.state = "idle"
        return self._result("idle", f"Stopped {self.name}. It is idle off the dock.")

    def return_to_dock(self) -> dict[str, Any]:
        self._require_controllable()
        if self.state in {"charging", "docked"}:
            return self._result(self.state, f"{self.name} is already at the dock.")
        if self.state == "returning":
            return self._result("returning", f"{self.name} is already returning to the dock.")
        self._record_job(complete=False)
        self.state = "returning"
        self._return_ticks = 0
        return self._result("returning", f"{self.name} is returning to the dock.")

    def find_me(self) -> dict[str, Any]:
        self._require_controllable()
        self.locator_playing = True
        return self._result("playing", f"Playing the locator sound on {self.name}.")

    def empty_dustbin(self) -> dict[str, Any]:
        self._require_controllable()
        if not self.supports_empty:
            raise unsupported_feature(
                "Emptying the dustbin",
                self.name,
                self.model,
                "This model has no auto-empty dock, so dust collection cannot run.",
            )
        if self.state not in {"charging", "docked"}:
            raise RoborockMcpError(f"{self.name} is {self.state}. Return it to the dock before emptying the dustbin.")
        self.dust_collection_count += 1
        self.state = "emptying"
        return self._result("emptying", f"Emptying the dustbin on {self.name}.")

    def wash_mop(self) -> dict[str, Any]:
        self._require_controllable()
        if not self.supports_wash:
            raise unsupported_feature(
                "Washing the mop",
                self.name,
                self.model,
                "This model has no mop-washing dock, so a mop wash cannot run.",
            )
        if self.state not in {"charging", "docked"}:
            raise RoborockMcpError(f"{self.name} is {self.state}. Return it to the dock before washing the mop.")
        self.state = "washing"
        return self._result("washing", f"Washing the mop on {self.name}.")

    def consumables(self) -> dict[str, Any]:
        self._require_controllable()
        return {
            "name": self.name,
            "device_id": self.device_id,
            "consumables": {
                "filter": _life(self.filter_used_hours, FILTER_HOURS),
                "main_brush": _life(self.main_brush_used_hours, MAIN_BRUSH_HOURS),
                "side_brush": _life(self.side_brush_used_hours, SIDE_BRUSH_HOURS),
                "sensors": _life(self.sensor_used_hours, SENSOR_HOURS),
            },
        }

    def clean_summary(self) -> dict[str, Any]:
        self._require_controllable()
        return clean_summary_payload(
            name=self.name,
            device_id=self.device_id,
            total_cleans=self.total_cleans,
            total_area_m2=round(self.total_area_m2, 1),
            total_duration_seconds=self.total_duration_seconds,
            dust_collection_count=self.dust_collection_count,
            recent_records=[record.as_dict() for record in self.records[:5]],
        )

    def set_fan_power(self, fan_power: str | int) -> dict[str, Any]:
        self._require_controllable()
        name, _code = parse_fan_power(fan_power)
        self.fan_power = name
        return self._result("ok", f"Set the fan on {self.name} to {name}.", fan_power=name)

    def _parse_mop(self, mop_mode: str | int) -> tuple[str, str]:
        if not self.supports_mop:
            raise unsupported_feature(
                "Setting a mop mode",
                self.name,
                self.model,
                "This model does not have a mop or water box.",
            )
        name, _code, kind = parse_mop_mode(mop_mode)
        return name, kind

    def _set_mop(self, name: str, kind: str) -> None:
        if kind == "water":
            self.water_mode = name
        else:
            self.mop_route = name

    def set_mop_mode(self, mop_mode: str | int) -> dict[str, Any]:
        self._require_controllable()
        name, kind = self._parse_mop(mop_mode)
        self._set_mop(name, kind)
        label = "water intensity" if kind == "water" else "mop route"
        return self._result(
            "ok",
            f"Set the {label} on {self.name} to {name}.",
            mop_mode=name,
            water_mode=self.water_mode,
            mop_route=self.mop_route,
        )


def _history() -> list[_Record]:
    return [
        _Record(begin=1_730_419_200, duration_seconds=3_120, area_m2=48.6, complete=True),
        _Record(begin=1_730_332_800, duration_seconds=2_880, area_m2=44.1, complete=True),
        _Record(begin=1_730_246_400, duration_seconds=1_140, area_m2=16.4, complete=False),
    ]


def qrevo_s() -> MockVacuum:
    return MockVacuum(
        name="Roborock Qrevo S",
        device_id="qrevo-s-001",
        model="roborock.vacuum.a104",
        rooms=[
            RoomRef("Kitchen", 16),
            RoomRef("Living Room", 17),
            RoomRef("Bedroom", 18),
            RoomRef("Hallway", 19),
        ],
        records=_history(),
    )


def s4_max() -> MockVacuum:
    """A V1 vacuum without a mop or auto-empty dock, for unsupported-feature errors."""
    return MockVacuum(
        name="Roborock S4 Max",
        device_id="s4-max-002",
        model="roborock.vacuum.a19",
        supports_mop=False,
        supports_empty=False,
        supports_wash=False,
        water_mode=None,
        mop_route=None,
        clear_water_box=None,
        dirty_water_box=None,
        battery=100,
        state="docked",
        rooms=[
            RoomRef("Living Room", 21),
            RoomRef("Bedroom", 22),
        ],
        records=_history()[:1],
        total_cleans=40,
        total_area_m2=960.0,
        total_duration_seconds=72_000,
        dust_collection_count=0,
    )


class MockBackend:
    """The simulated account. One Qrevo S by default."""

    def __init__(self, devices: list[MockVacuum]) -> None:
        self._devices = devices

    def add_device(self, device: MockVacuum) -> None:
        self._devices.append(device)

    def _pick(self, device_id: str | None) -> MockVacuum:
        chosen = pick_device([device.reference() for device in self._devices], device_id)
        return next(device for device in self._devices if device.device_id == chosen.device_id)

    async def list_devices(self) -> dict[str, Any]:
        return device_listing_payload([device.reference() for device in self._devices])

    async def get_status(self, device_id: str | None) -> dict[str, Any]:
        return self._pick(device_id).status()

    async def get_rooms(self, device_id: str | None) -> dict[str, Any]:
        return self._pick(device_id).rooms_payload()

    async def start_clean(
        self,
        device_id: str | None,
        fan_power: str | int | None,
        mop_mode: str | int | None,
    ) -> dict[str, Any]:
        return self._pick(device_id).start_clean(fan_power, mop_mode)

    async def clean_rooms(
        self,
        device_id: str | None,
        rooms: list[str | int],
        repeat: int,
    ) -> dict[str, Any]:
        return self._pick(device_id).clean_rooms(rooms, repeat)

    async def pause_clean(self, device_id: str | None) -> dict[str, Any]:
        return self._pick(device_id).pause_clean()

    async def resume_clean(self, device_id: str | None) -> dict[str, Any]:
        return self._pick(device_id).resume_clean()

    async def stop_clean(self, device_id: str | None) -> dict[str, Any]:
        return self._pick(device_id).stop_clean()

    async def return_to_dock(self, device_id: str | None) -> dict[str, Any]:
        return self._pick(device_id).return_to_dock()

    async def find_me(self, device_id: str | None) -> dict[str, Any]:
        return self._pick(device_id).find_me()

    async def empty_dustbin(self, device_id: str | None) -> dict[str, Any]:
        return self._pick(device_id).empty_dustbin()

    async def wash_mop(self, device_id: str | None) -> dict[str, Any]:
        return self._pick(device_id).wash_mop()

    async def get_consumables(self, device_id: str | None) -> dict[str, Any]:
        return self._pick(device_id).consumables()

    async def get_clean_summary(self, device_id: str | None) -> dict[str, Any]:
        return self._pick(device_id).clean_summary()

    async def set_fan_power(self, device_id: str | None, fan_power: str | int) -> dict[str, Any]:
        return self._pick(device_id).set_fan_power(fan_power)

    async def set_mop_mode(self, device_id: str | None, mop_mode: str | int) -> dict[str, Any]:
        return self._pick(device_id).set_mop_mode(mop_mode)


_backend: MockBackend | None = None


def _wants_second_device() -> bool:
    try:
        return int(os.environ.get("ROBOROCK_MOCK_DEVICES", "1")) >= 2
    except ValueError:
        return False


def reset_mock_state() -> MockBackend:
    """Rebuild the simulated home from the current environment."""
    global _backend
    devices = [qrevo_s()]
    if _wants_second_device():
        devices.append(s4_max())
    _backend = MockBackend(devices)
    return _backend


def get_mock_backend() -> MockBackend:
    global _backend
    if _backend is None:
        return reset_mock_state()
    return _backend
