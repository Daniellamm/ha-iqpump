"""Validate a complete weekly schedule before encoding an i2d replacement."""

from __future__ import annotations

from datetime import time
import hashlib
from itertools import pairwise
import json
import re

from .const import PUMP_RPM_MAX, PUMP_RPM_MIN
from .schedule import _DAYS, _MAX_NAME, _MAX_SLOTS, Program, parse_schedule

_FIELDS = {"name", "enabled", "days", "start", "stop", "rpm"}
_CLOCK = re.compile(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]")
_UNSAFE = frozenset("|&=+%?#;<>\\{}`")
_DAY = 24 * 60
_WEEK = 7 * _DAY


def _clock(value: object, slot: int) -> time:
    if not isinstance(value, str) or not _CLOCK.fullmatch(value):
        raise ValueError(f"Program {slot} needs 24-hour start and stop times in HH:MM format.")
    return time.fromisoformat(value)


def _program(row: dict, slot: int) -> Program:
    if not isinstance(row, dict) or row.keys() != _FIELDS:
        raise ValueError(f"Program {slot} needs exactly name, enabled, days, start, stop and rpm.")
    name, enabled, days, rpm = (row[key] for key in ("name", "enabled", "days", "rpm"))
    if not isinstance(name, str) or len(name) > _MAX_NAME or not name.isprintable():
        raise ValueError(f"Use at most {_MAX_NAME} printable characters for program {slot}.")
    if _UNSAFE.intersection(name):
        raise ValueError(f"Remove special separators from the name of program {slot}.")
    if type(enabled) is not bool:
        raise ValueError(f"Program {slot} needs a true or false enabled setting.")
    if (
        not isinstance(days, list)
        or len(days) > 7
        or any(not isinstance(day, str) or day not in _DAYS for day in days)
        or len(set(days)) != len(days)
    ):
        raise ValueError(f"Select each weekday at most once for program {slot}.")
    if type(rpm) is not int:
        raise ValueError(f"Program {slot} needs a whole-number speed in RPM.")
    return Program(
        name=name,
        enabled=enabled,
        days=tuple(i for i, day in enumerate(_DAYS) if day in days),
        start=_clock(row["start"], slot),
        stop=_clock(row["stop"], slot),
        rpm=rpm,
    )


def _check_windows(programs: tuple[Program, ...]) -> None:
    """Compare half-open intervals in minutes since Sunday, splitting at week end."""
    spans = []
    for slot, program in enumerate(programs, 1):
        if not program.enabled:
            continue
        start = program.start.hour * 60 + program.start.minute
        stop = program.stop.hour * 60 + program.stop.minute
        if stop < start:
            stop += _DAY
        for day in program.days:
            begin = day * _DAY + start
            end = day * _DAY + stop
            spans.append((begin, min(end, _WEEK), slot))
            if end > _WEEK:
                spans.append((0, end - _WEEK, slot))
    for (_, end, first), (begin, _, second) in pairwise(sorted(spans)):
        if begin < end:
            raise ValueError(f"Programs {first} and {second} overlap. Adjust their days or times.")


def _encode(program: Program) -> str:
    flags = "".join("Y" if i in program.days else "N" for i in range(7))
    enabled = "Y" if program.enabled else "N"
    return (
        f"{enabled}{program.start:%H%M}{program.stop:%H%M}"
        f"{program.rpm:04d}{flags}{program.name}"
    )


def program_rows(programs: tuple[Program, ...]) -> list[dict]:
    """Translate to the lossless editor shape, separate from the dashboard fields."""
    return [
        {
            "name": p.name,
            "enabled": p.enabled,
            "days": [_DAYS[i] for i in p.days],
            "start": p.start.strftime("%H:%M"),
            "stop": p.stop.strftime("%H:%M"),
            "rpm": p.rpm,
        }
        for p in programs
    ]


def editor_snapshot(state: dict, programs: tuple[Program, ...]) -> dict:
    """Bind each draft to this pump's programs, mode, time zone and RPM limits."""
    mode = state.get("opmode")
    modes = {"0": "Schedule", "1": "Custom", "2": "Stop"}
    if (
        not programs or not isinstance(mode, str) or mode not in modes
        or state.get("runstate") not in ("on", "off")
    ):
        raise ValueError("Schedule editing requires a connected pump in Auto, Custom or Stop.")
    limits = []
    for key, default in (("globalrpmmin", PUMP_RPM_MIN), ("globalrpmmax", PUMP_RPM_MAX)):
        raw = state.get(key, default)
        if type(raw) not in (str, int) or not re.fullmatch(r"[0-9]{1,4}", str(raw)):
            raise ValueError("Unable to verify the pump's speed limits.")
        limits.append(int(raw))
    low, high = max(PUMP_RPM_MIN, limits[0]), min(PUMP_RPM_MAX, limits[1])
    if low > high or not limits[0]:
        raise ValueError("Invalid pump speed limits.")
    zone = state.get("timezone")
    view = {
        "programs": program_rows(programs),
        "min_rpm": low, "max_rpm": high,
        "mode": modes[mode],
        "timezone": zone if isinstance(zone, str) and len(zone) <= 128 else None,
    }
    view["revision"] = hashlib.sha256(json.dumps(view, sort_keys=True).encode()).hexdigest()
    return view


def validate_draft(state: dict, original: tuple[Program, ...], revision: str, rows: list) -> str:
    """Run the same checks at review and immediately before a save."""
    current = editor_snapshot(state, original)
    if revision != current["revision"]:
        raise ValueError("The pump or its schedule changed. Reopen the editor and review again.")
    value = encode_schedule(
        rows, min_rpm=current["min_rpm"], max_rpm=current["max_rpm"], original=original
    )
    if parse_schedule(value) == original:
        raise ValueError("There are no changes to save.")
    return value


def encode_schedule(
    rows: list[dict], *, min_rpm: int, max_rpm: int, original: tuple[Program, ...] = ()
) -> str:
    """Return a validated replacement, preserving existing names and exact speeds."""
    if not isinstance(rows, list) or not 1 <= len(rows) <= _MAX_SLOTS:
        raise ValueError("Keep between 1 and 10 programs. All programs may be disabled.")
    if (
        type(min_rpm) is not int or type(max_rpm) is not int
        or not 0 < min_rpm <= max_rpm <= 9999
    ):
        raise ValueError("The controller's speed limits are missing or invalid.")
    if (
        not isinstance(original, tuple) or len(original) > _MAX_SLOTS
        or not all(isinstance(item, Program) for item in original)
    ):
        raise ValueError("Reload the existing schedule before editing.")
    lower, upper = max(min_rpm, PUMP_RPM_MIN), min(max_rpm, PUMP_RPM_MAX)
    if lower > upper:
        raise ValueError("The controller's speed limits are outside the supported range.")

    programs = tuple(_program(row, i) for i, row in enumerate(rows, 1))
    # Reserve exact matches first so deleting a slot preserves later rows.
    # Each original can exempt at most one row from the 50 RPM edit step.
    remaining = dict(enumerate(original, 1))
    unchanged = set()
    for slot, program in enumerate(programs, 1):
        match = next((i for i, old in remaining.items() if old == program), None)
        if match is not None:
            unchanged.add(slot)
            del remaining[match]

    for slot, program in enumerate(programs, 1):
        previous = program if slot in unchanged else remaining.get(slot)
        if slot in unchanged and not program.enabled and program.rpm == 0:
            continue  # Preserve an existing inactive controller placeholder.
        if not program.name.strip() and (previous is None or previous.name != program.name):
            raise ValueError(f"Enter a name for program {slot}.")
        if not program.days:
            raise ValueError(f"Select at least one weekday for program {slot}.")
        if program.start == program.stop:
            raise ValueError(f"Choose different start and stop times for program {slot}.")
        if not lower <= program.rpm <= upper:
            raise ValueError(f"Program {slot} is outside the pump's speed limits.")
        if program.rpm % 50 and (previous is None or previous.rpm != program.rpm):
            raise ValueError(f"Use increments of 50 RPM when changing program {slot}.")

    _check_windows(programs)
    encoded = "|".join(_encode(program) for program in programs)
    if parse_schedule(encoded) != programs:
        raise ValueError("The edited schedule could not be verified.")
    return encoded
