"""Fan power and mop / water-box values shared by the live and mock backends."""

from __future__ import annotations

from typing import TypeGuard

from roborock_mcp.errors import RoborockMcpError

# Suction codes copied from python-roborock VacuumModes
# (roborock.data.v1.v1_clean_modes). That enum gives gentle and off the same
# code, so off is accepted and reported as gentle. max_plus is a separate code.
# tests/test_fan_modes.py fails if these numbers drift from the installed library.
# The library stays out of this module so mock mode does not import it.
FAN_MODES: dict[str, int] = {
    "quiet": 101,
    "balanced": 102,
    "turbo": 103,
    "max": 104,
    "max_plus": 108,
    "gentle": 105,
}
FAN_ALIASES = {
    "off": "gentle",
    "silent": "quiet",
    "silence": "quiet",
    "normal": "balanced",
    "standard": "balanced",
    "high": "turbo",
    "power": "max",
}
FAN_CODE_NAMES = {code: name for name, code in FAN_MODES.items()}
_PUBLIC_FAN_NAMES = list(FAN_MODES)
FAN_POWER_LIST = (
    ", ".join(_PUBLIC_FAN_NAMES[:-1]) + f", or {_PUBLIC_FAN_NAMES[-1]} (off is an alias of {FAN_ALIASES['off']})"
)

WATER_MODES: dict[str, int] = {
    "off": 200,
    "low": 201,
    "mild": 201,
    "medium": 202,
    "high": 203,
    "intense": 203,
}
WATER_CODE_NAMES = {200: "off", 201: "low", 202: "medium", 203: "high"}

MOP_ROUTES: dict[str, int] = {
    "standard": 300,
    "deep": 301,
    "custom": 302,
    "deep_plus": 303,
    "fast": 304,
}
ROUTE_CODE_NAMES = {300: "standard", 301: "deep", 302: "custom", 303: "deep_plus", 304: "fast"}

_CLEANING_DETAILS = {
    "cleaning",
    "spot_cleaning",
    "zoned_cleaning",
    "segment_cleaning",
    "mapping",
    "going_to_target",
    "robot_status_mopping",
    "clean_mop_cleaning",
    "clean_mop_mopping",
    "segment_mopping",
    "segment_clean_mop_cleaning",
    "segment_clean_mop_mopping",
    "zoned_mopping",
    "zoned_clean_mop_cleaning",
    "zoned_clean_mop_mopping",
}
_RETURNING_DETAILS = {
    "returning_home",
    "docking",
    "going_to_wash_the_mop",
    "back_to_dock_washing_duster",
}


def simplify_state(detail: str | None, battery: int | None) -> str:
    """Collapse Roborock state names into a short assistant-facing state."""
    name = (detail or "unknown").lower()
    if name in {"error", "charging_problem", "locked"}:
        return "error"
    if name == "paused":
        return "paused"
    if name in _RETURNING_DETAILS or name == "returning":
        return "returning"
    if name in _CLEANING_DETAILS:
        return "cleaning"
    if name in {"charging_complete", "docked"} or (name == "charging" and battery == 100):
        return "docked"
    if name == "charging":
        return "charging"
    if name in {"idle", "charger_disconnected", "starting"}:
        return "idle"
    if name == "emptying_the_bin":
        return "emptying"
    if name in {"washing_the_mop", "washing_the_mop_2"}:
        return "washing"
    return name


def _name_for_code(names: dict[int, str], code: int | None) -> str | None:
    return None if code is None else names.get(code, str(code))


def fan_name_for_code(code: int | None) -> str | None:
    return _name_for_code(FAN_CODE_NAMES, code)


def water_name_for_code(code: int | None) -> str | None:
    return _name_for_code(WATER_CODE_NAMES, code)


def route_name_for_code(code: int | None) -> str | None:
    return _name_for_code(ROUTE_CODE_NAMES, code)


def _key(value: str) -> str:
    return value.strip().lower().replace("-", "_").replace(" ", "_")


def mode_given(value: str | int | None) -> TypeGuard[str | int]:
    """Whether an optional fan or mop argument was actually supplied."""
    return value is not None and bool(str(value).strip())


def parse_fan_power(value: str | int) -> tuple[str, int]:
    """Return ``(name, code)`` for a fan power name or numeric code."""
    if isinstance(value, int) or (isinstance(value, str) and value.strip().isdigit()):
        code = int(value)
        name = FAN_CODE_NAMES.get(code)
        if name is None:
            known = ", ".join(f"{number} ({label})" for number, label in FAN_CODE_NAMES.items())
            raise RoborockMcpError(f"Unknown fan power code {code}. Known codes: {known}.")
        return name, code
    if not isinstance(value, str) or not value.strip():
        raise RoborockMcpError(f"Pass a fan power: {FAN_POWER_LIST}, or a numeric code.")
    key = FAN_ALIASES.get(_key(value), _key(value))
    if key not in FAN_MODES:
        raise RoborockMcpError(f"Unknown fan power '{value}'. Use {FAN_POWER_LIST}, or a numeric code.")
    return key, FAN_MODES[key]


def parse_mop_mode(value: str | int) -> tuple[str, int, str]:
    """Return ``(name, code, kind)`` where kind is ``water`` or ``route``.

    Water-box intensity uses off/low/medium/high. Mop route uses standard/deep/deep_plus/fast.
    """
    if isinstance(value, int) or (isinstance(value, str) and value.strip().isdigit()):
        code = int(value)
        if code in WATER_CODE_NAMES:
            return WATER_CODE_NAMES[code], code, "water"
        if code in ROUTE_CODE_NAMES:
            return ROUTE_CODE_NAMES[code], code, "route"
        raise RoborockMcpError(
            f"Unknown mop mode code {code}. "
            "Water intensity is off/low/medium/high (200-203). "
            "Mop route is standard/deep/deep_plus/fast (300-304)."
        )
    if not isinstance(value, str) or not value.strip():
        raise RoborockMcpError("Pass a mop mode: off, low, medium, or high, or a route such as standard or deep.")
    key = _key(value)
    if key in MOP_ROUTES:
        return key, MOP_ROUTES[key], "route"
    if key in WATER_MODES:
        code = WATER_MODES[key]
        return WATER_CODE_NAMES[code], code, "water"
    raise RoborockMcpError(
        f"Unknown mop mode '{value}'. "
        "Use water intensity off, low, medium, or high, "
        "or mop route standard, deep, deep_plus, or fast."
    )
