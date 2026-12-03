"""Documented fan names, accepted inputs, and python-roborock suction codes."""

from __future__ import annotations

from pathlib import Path

from mcp import Client
from roborock.data.v1.v1_clean_modes import VacuumModes

from roborock_mcp.errors import RoborockMcpError
from roborock_mcp.mock import reset_mock_state
from roborock_mcp.modes import FAN_ALIASES, FAN_MODES, FAN_POWER_LIST, fan_name_for_code, parse_fan_power
from tests.helpers import mcp_session

ROOT = Path(__file__).resolve().parents[1]
_LIBRARY_FAN_MODES = (
    VacuumModes.QUIET,
    VacuumModes.BALANCED,
    VacuumModes.TURBO,
    VacuumModes.MAX,
    VacuumModes.MAX_PLUS,
    VacuumModes.GENTLE,
)


def test_public_fan_modes_match_python_roborock() -> None:
    assert VacuumModes.OFF.code == VacuumModes.GENTLE.code
    assert FAN_MODES == {mode.value: mode.code for mode in _LIBRARY_FAN_MODES}
    assert FAN_ALIASES["off"] == VacuumModes.GENTLE.value
    assert "max_plus" in FAN_MODES
    assert "off" not in FAN_MODES

    for mode in _LIBRARY_FAN_MODES:
        assert parse_fan_power(mode.value) == (mode.value, mode.code)
        assert parse_fan_power(mode.code) == (mode.value, mode.code)
        assert parse_fan_power(str(mode.code)) == (mode.value, mode.code)
        assert fan_name_for_code(mode.code) == mode.value

    assert parse_fan_power(VacuumModes.OFF.value) == (VacuumModes.GENTLE.value, VacuumModes.OFF.code)
    assert parse_fan_power("OFF") == parse_fan_power("off")
    assert FAN_POWER_LIST == ("quiet, balanced, turbo, max, max_plus, or gentle (off is an alias of gentle)")


def test_unknown_fan_power_names_the_public_list() -> None:
    try:
        parse_fan_power("ludicrous")
    except RoborockMcpError as exc:
        message = str(exc)
    else:
        raise AssertionError("ludicrous should be rejected")
    assert FAN_POWER_LIST in message


def test_readme_and_skill_use_the_public_fan_list() -> None:
    readme = (ROOT / "README.md").read_text()
    skill = (ROOT / "skills/roborock/SKILL.md").read_text()
    tools = (ROOT / "src/roborock_mcp/tools.py").read_text()
    assert FAN_POWER_LIST in readme
    assert FAN_POWER_LIST in skill
    assert tools.count(FAN_POWER_LIST) >= 2


@mcp_session
async def test_tool_descriptions_publish_the_fan_list(client: Client) -> None:
    listed = await client.list_tools()
    descriptions = {tool.name: tool.description or "" for tool in listed.tools}
    assert FAN_POWER_LIST in descriptions["set_fan_power"]
    assert FAN_POWER_LIST in descriptions["start_clean"]


async def test_mock_accepts_the_same_fan_names() -> None:
    backend = reset_mock_state()
    for mode in _LIBRARY_FAN_MODES:
        result = await backend.set_fan_power(None, mode.value)
        assert result["fan_power"] == mode.value
        assert (await backend.get_status(None))["fan_power"] == mode.value

    alias = await backend.set_fan_power(None, VacuumModes.OFF.value)
    assert alias["fan_power"] == VacuumModes.GENTLE.value
    assert (await backend.get_status(None))["fan_power"] == VacuumModes.GENTLE.value

    started = await backend.start_clean(None, VacuumModes.MAX_PLUS.value, None)
    assert started["fan_power"] == VacuumModes.MAX_PLUS.value
    await backend.stop_clean(None)
    started_off = await backend.start_clean(None, "off", None)
    assert started_off["fan_power"] == VacuumModes.GENTLE.value
    assert (await backend.get_status(None))["fan_power"] == VacuumModes.GENTLE.value
