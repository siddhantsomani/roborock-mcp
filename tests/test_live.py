"""The live backend against a fake device manager. No network, no real vacuum."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from roborock import (
    ClearWaterBoxStatus,
    DirtyWaterBoxStatus,
    RoborockChargeStatus,
    RoborockCommand,
    RoborockDockErrorCode,
    RoborockDockState,
    RoborockErrorCode,
    RoborockStateCode,
)
from roborock.data.v1.v1_clean_modes import VacuumModes
from roborock.exceptions import RoborockException

from roborock_mcp import devices
from roborock_mcp.auth import Session
from roborock_mcp.errors import RoborockMcpError
from roborock_mcp.redact import register_secret

SECRET = "live-session-token-sentinel"
_REGION = {"r": "US", "a": "https://api.example", "m": "ssl://mqtt.example:8883", "l": "https://wood.example"}


class FakeTrait(SimpleNamespace):
    """A trait whose refresh() is counted and can be made to fail."""

    refreshes = 0
    failure: Exception | None = None

    async def refresh(self) -> None:
        self.refreshes += 1
        if self.failure is not None:
            raise self.failure


class FakeCommand:
    def __init__(self) -> None:
        self.sent: list[tuple[RoborockCommand, Any]] = []
        self.failure: Exception | None = None

    async def send(self, command: RoborockCommand, params: Any = None) -> None:
        if self.failure is not None:
            raise self.failure
        self.sent.append((command, params))


class FakeCleanSummary(FakeTrait):
    fetched: list[int]

    async def get_clean_record(self, record_id: int) -> Any:
        self.fetched.append(record_id)
        if record_id == 2:
            raise RoborockException("record unavailable")
        return _record(begin=record_id * 86_400)


class FakeDock:
    started = 0

    async def start_dust_collection(self) -> None:
        self.started += 1

    async def start_wash(self) -> None:
        self.started += 1


def _record(begin: int) -> SimpleNamespace:
    return SimpleNamespace(begin=begin, duration=600, square_meter_area=12.5, complete=1)


def _props(**overrides: Any) -> SimpleNamespace:
    props = SimpleNamespace(
        starts=0,
        command=FakeCommand(),
        status=FakeTrait(
            battery=100,
            state_name="charging",
            state=RoborockStateCode.charging,
            charge_status=RoborockChargeStatus.charging,
            error_code=None,
            fan_speed_name="balanced",
            fan_power=102,
            water_mode_name=None,
            water_box_mode=203,
            water_box_status=1,
            water_box_carriage_status=1,
            mop_route_name="standard",
            mop_mode=300,
            square_meter_clean_area=0.0,
            clean_time=0,
            clear_water_box_status=ClearWaterBoxStatus.okay,
            dirty_water_box_status=DirtyWaterBoxStatus.okay,
            dock_error_status=RoborockDockErrorCode.ok,
        ),
        rooms=FakeTrait(
            rooms=[SimpleNamespace(name="Kitchen", segment_id=16), SimpleNamespace(name="Hallway", segment_id=19)]
        ),
        consumables=FakeTrait(
            filter_work_time=54_000, main_brush_work_time=0, side_brush_work_time=None, sensor_dirty_time=108_000
        ),
        clean_summary=FakeCleanSummary(
            clean_count=7,
            clean_time=7_200,
            square_meter_clean_area=90.0,
            dust_collection_count=3,
            records=[1, 3, 2],
            last_clean_record=_record(begin=3 * 86_400),
            fetched=[],
        ),
        dust_collection=FakeDock(),
        wash_towel_mode=None,
    )

    async def start() -> None:
        props.starts += 1

    props.start = start
    for key, value in overrides.items():
        setattr(props, key, value)
    return props


def _device(duid: str = "abc", name: str = "Rocky", props: Any = None, **extra: Any) -> SimpleNamespace:
    return SimpleNamespace(
        duid=duid,
        name=name,
        product=SimpleNamespace(model="roborock.vacuum.a104"),
        device_info=SimpleNamespace(online=True, pv="1.0"),
        v1_properties=props,
        **extra,
    )


class FakeManager:
    def __init__(self, fleet: list[Any]) -> None:
        self.fleet = fleet
        self.closed = False

    async def get_devices(self) -> list[Any]:
        return self.fleet

    async def close(self) -> None:
        self.closed = True


def _session(email: str = "owner@example.com") -> Session:
    return Session(
        email=email,
        mock=False,
        base_url="https://usiot.roborock.com",
        user_data={"token": SECRET, "rriot": {"u": "user", "s": "s", "h": "h", "k": "key-material", "r": _REGION}},
    )


@pytest.fixture
async def home(monkeypatch: pytest.MonkeyPatch):
    """Install a fake device manager and hand back a function that opens a backend on it."""
    from roborock.devices import device_manager

    managers: list[FakeManager] = []

    async def create(_params: Any) -> FakeManager:
        return managers[-1]

    monkeypatch.setattr(device_manager, "create_device_manager", create)

    async def open_home(*fleet: Any, session: Session | None = None):
        managers.append(FakeManager(list(fleet)))
        return await devices.get_live_backend(session or _session())

    open_home.managers = managers  # type: ignore[attr-defined]
    yield open_home
    await devices.shutdown_live()


async def test_status_and_listing_come_from_the_device(home) -> None:
    props = _props()
    backend = await home(_device(props=props))
    assert await backend.list_devices() == {
        "count": 1,
        "devices": [
            {"name": "Rocky", "device_id": "abc", "model": "roborock.vacuum.a104", "online": True, "protocol": "v1"}
        ],
    }
    status = await backend.get_status(None)
    assert status["state"] == "docked"
    assert status["battery"] == 100
    assert status["dock"] == "full"
    assert status["charging"] is False
    assert status["fan_power"] == "balanced"
    assert status["water_mode"] == "high"
    assert status["mop_route"] == "standard"
    assert status["clear_water_box"] == "okay"
    assert status["dirty_water_box"] == "okay"
    assert status["error"] is None
    assert status["dock_error"] is None
    assert props.status.refreshes == 1

    rooms = await backend.get_rooms(None)
    assert rooms["rooms"] == [{"name": "Kitchen", "segment_id": 16}, {"name": "Hallway", "segment_id": 19}]

    consumables = (await backend.get_consumables(None))["consumables"]
    assert consumables["filter"] == {"used_hours": 15.0, "remaining_hours": 135.0, "remaining_percent": 90.0}
    assert consumables["sensors"]["remaining_percent"] == 0.0
    assert consumables["side_brush"] is None


async def test_status_names_dock_water_box_and_library_errors(home) -> None:
    props = _props()
    status = props.status
    status.battery = 64
    status.state_name = "charging"
    status.state = RoborockStateCode.charging
    status.charge_status = RoborockChargeStatus.charging
    status.clear_water_box_status = ClearWaterBoxStatus.out_of_water
    status.dirty_water_box_status = DirtyWaterBoxStatus.full_not_installed
    status.dock_error_status = RoborockDockErrorCode.water_empty
    status.error_code = RoborockErrorCode.none
    backend = await home(_device(props=props))

    payload = await backend.get_status(None)
    assert payload["state"] == "charging"
    assert payload["dock"] == "charging"
    assert payload["charging"] is True
    assert payload["clear_water_box"] == "out of water"
    assert payload["dirty_water_box"] == "full not installed"
    assert payload["dock_error"] == "water empty"
    assert payload["error"] is None
    # The raw water-box integers are not a library enum, so they are not renamed.
    assert payload["clear_water_box"] != "installed"
    assert "water empty" in payload["summary"]
    assert "out of water" in payload["summary"]
    assert "full not installed" in payload["summary"]

    status.battery = 100
    payload = await backend.get_status(None)
    assert payload["state"] == "docked"
    assert payload["dock"] == "full"
    assert payload["charging"] is False

    status.battery = 40
    status.dock_state = RoborockDockState.off_peak_waiting
    payload = await backend.get_status(None)
    assert payload["state"] == "charging"
    assert payload["dock"] == "off peak waiting"
    assert payload["charging"] is False
    assert "off-peak" in payload["summary"]

    del status.dock_state
    status.state_name = "emptying_the_bin"
    status.state = RoborockStateCode.emptying_the_bin
    payload = await backend.get_status(None)
    assert payload["state"] == "emptying"
    assert payload["dock"] == "dusting"
    assert payload["charging"] is False

    status.state_name = "error"
    status.state = RoborockStateCode.error
    status.error_code = RoborockErrorCode.bumper_stuck
    status.dock_error_status = RoborockDockErrorCode.ok
    status.clear_water_box_status = ClearWaterBoxStatus.okay
    status.dirty_water_box_status = DirtyWaterBoxStatus.okay
    payload = await backend.get_status(None)
    assert payload["state"] == "error"
    assert payload["error"] == "bumper stuck"
    assert payload["dock"] == "idle"
    assert payload["dock_error"] is None
    assert "bumper stuck" in payload["summary"]

    status.error_code = RoborockErrorCode(4242)
    status.dock_error_status = RoborockDockErrorCode(4242)
    status.state_name = "charging"
    status.state = RoborockStateCode.charging
    status.battery = 50
    payload = await backend.get_status(None)
    assert payload["error"] is None
    assert payload["dock_error"] is None
    assert "4242" not in payload["summary"]


async def test_commands_reach_the_vacuum_in_order(home) -> None:
    props = _props()
    backend = await home(_device(props=props))
    sent = props.command.sent

    started = await backend.start_clean(None, "quiet", "high")
    assert started["status"] == "cleaning"
    assert sent == [
        (RoborockCommand.SET_CUSTOM_MODE, [101]),
        (RoborockCommand.SET_WATER_BOX_CUSTOM_MODE, [203]),
        (RoborockCommand.APP_START, None),
    ]

    sent.clear()
    await backend.pause_clean(None)
    await backend.resume_clean(None)
    assert sent == [(RoborockCommand.APP_PAUSE, None), (RoborockCommand.APP_START, None)]

    sent.clear()
    cleaned = await backend.clean_rooms(None, ["hallway", 16], 2)
    assert [room["segment_id"] for room in cleaned["rooms"]] == [19, 16]
    await backend.resume_clean(None)
    await backend.stop_clean(None)
    await backend.resume_clean(None)
    assert sent == [
        (RoborockCommand.APP_SEGMENT_CLEAN, [{"segments": [19, 16], "repeat": 2}]),
        (RoborockCommand.RESUME_SEGMENT_CLEAN, None),
        (RoborockCommand.APP_STOP, None),
        (RoborockCommand.APP_START, None),
    ]

    sent.clear()
    assert (await backend.set_mop_mode(None, "deep"))["mop_mode"] == "deep"
    assert (await backend.set_fan_power(None, "turbo"))["fan_power"] == "turbo"
    await backend.return_to_dock(None)
    await backend.find_me(None)
    assert sent == [
        (RoborockCommand.SET_MOP_MODE, [301]),
        (RoborockCommand.SET_CUSTOM_MODE, [103]),
        (RoborockCommand.APP_CHARGE, None),
        (RoborockCommand.FIND_ME, None),
    ]


async def test_fan_modes_send_library_suction_codes(home) -> None:
    """Each documented fan name, and the off alias, sends that VacuumModes code."""
    props = _props()
    backend = await home(_device(props=props))
    sent = props.command.sent
    modes = (
        VacuumModes.QUIET,
        VacuumModes.BALANCED,
        VacuumModes.TURBO,
        VacuumModes.MAX,
        VacuumModes.MAX_PLUS,
        VacuumModes.GENTLE,
    )

    for mode in modes:
        sent.clear()
        result = await backend.set_fan_power(None, mode.value)
        assert result["fan_power"] == mode.value
        assert sent == [(RoborockCommand.SET_CUSTOM_MODE, [mode.code])]

        sent.clear()
        await backend.start_clean(None, str(mode.code), None)
        assert sent[0] == (RoborockCommand.SET_CUSTOM_MODE, [mode.code])

    sent.clear()
    alias = await backend.set_fan_power(None, VacuumModes.OFF.value)
    assert VacuumModes.OFF.code == VacuumModes.GENTLE.code
    assert alias["fan_power"] == VacuumModes.GENTLE.value
    assert sent == [(RoborockCommand.SET_CUSTOM_MODE, [VacuumModes.OFF.code])]


async def test_bad_arguments_send_nothing(home) -> None:
    props = _props()
    backend = await home(_device(props=props))
    with pytest.raises(RoborockMcpError, match="between 1 and 3"):
        await backend.clean_rooms(None, ["Kitchen"], 0)
    with pytest.raises(RoborockMcpError, match="Attic"):
        await backend.clean_rooms(None, ["Attic"], 1)
    with pytest.raises(RoborockMcpError, match="ludicrous"):
        await backend.start_clean(None, "ludicrous", None)
    assert props.command.sent == []


async def test_library_failures_become_redacted_errors(home) -> None:
    register_secret(SECRET)
    props = _props()
    backend = await home(_device(props=props))

    props.command.failure = RoborockException(f"denied for {SECRET}")
    with pytest.raises(RoborockMcpError, match="rejected that command") as rejected:
        await backend.pause_clean(None)
    assert SECRET not in str(rejected.value)
    assert "[redacted]" in str(rejected.value)

    props.status.failure = RoborockException("timeout")
    with pytest.raises(RoborockMcpError, match="Could not read status from Rocky. \\(timeout\\)"):
        await backend.get_status(None)

    with pytest.raises(RoborockMcpError, match="Could not set mop mode on Rocky"):
        await backend.set_mop_mode(None, "low")


async def test_dock_features_and_other_protocols(home) -> None:
    props = _props()
    other = _device(duid="q10", name="Quill", props=None, b01_q10_properties=object())
    backend = await home(_device(props=props), other)

    with pytest.raises(RoborockMcpError, match="device_id"):
        await backend.get_status(None)
    assert (await backend.empty_dustbin("abc"))["status"] == "emptying"
    assert props.dust_collection.started == 1
    with pytest.raises(RoborockMcpError, match="Washing the mop is not supported on Rocky"):
        await backend.wash_mop("abc")

    listed = await backend.list_devices()
    assert [device["protocol"] for device in listed["devices"]] == ["v1", "b01-q10"]
    with pytest.raises(RoborockMcpError, match="Only V1"):
        await backend.get_status("q10")


async def test_clean_summary_reuses_the_newest_record(home) -> None:
    props = _props()
    backend = await home(_device(props=props))
    summary = await backend.get_clean_summary(None)
    assert summary["total_cleans"] == 7
    assert summary["total_duration_hours"] == 2.0
    assert summary["recent_records"] == [
        {"started_at": "1970-01-04T00:00:00Z", "duration_seconds": 600, "area_m2": 12.5, "complete": True},
        {"record_id": 2},
        {"started_at": "1970-01-02T00:00:00Z", "duration_seconds": 600, "area_m2": 12.5, "complete": True},
    ]
    # Record 3 came with the summary refresh, so only the older two are fetched.
    assert sorted(props.clean_summary.fetched) == [1, 2]


async def test_backend_is_cached_per_session_and_closed_on_change(home) -> None:
    first = await home(_device(props=_props()))
    await first.list_devices()
    assert await devices.get_live_backend(_session()) is first

    second = await home(_device(props=_props()), session=_session("other@example.com"))
    assert second is not first
    assert home.managers[0].closed is True

    await second.list_devices()
    await devices.shutdown_live()
    assert home.managers[1].closed is True
