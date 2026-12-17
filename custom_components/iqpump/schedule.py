"""Decode i2d weekly schedule records and evaluate planned windows only.

The record layout is documented in flz/iaqualink-py issue 36 (2024-04-18).
Window membership cannot establish pump activity or resolve manual overrides.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
import re
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

_DAYS = ("Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat")
_MAX_SLOTS = 10
_MAX_NAME = 128
_RECORD = re.compile(r"([YN])([0-9]{4})([0-9]{4})([0-9]{4})([YN]{7})([^|]*)")
_ZONE = re.compile(r"[A-Za-z0-9_+-]+(?:/[A-Za-z0-9_+-]+)*")


@dataclass(frozen=True)
class Program:
    """One controller slot. Day flags refer to the day the window starts."""

    name: str
    enabled: bool
    days: tuple[int, ...]
    start: time
    stop: time
    rpm: int


def _clock(hhmm: str) -> time:
    return time(int(hhmm[:2]), int(hhmm[2:]))


def parse_schedule(value: object) -> tuple[Program, ...]:
    """Reject the whole value on a malformed slot to avoid renumbering others."""
    if not isinstance(value, str) or not value or len(value) > _MAX_SLOTS * (21 + _MAX_NAME):
        raise ValueError("Missing or invalid schedule")
    records = value.removesuffix("|").split("|")
    if len(records) > _MAX_SLOTS:
        raise ValueError("Too many schedule slots")
    programs = []
    for record in records:
        match = _RECORD.fullmatch(record)
        if match is None:
            raise ValueError("Invalid schedule record")
        enabled, start, stop, rpm, flags, name = match.groups()
        if len(name) > _MAX_NAME or not name.isprintable():
            raise ValueError("Invalid schedule name")
        if enabled == "Y" and start == stop:
            raise ValueError("Ambiguous schedule duration")
        if enabled == "Y" and int(rpm) == 0:
            raise ValueError("Invalid schedule speed")
        programs.append(
            Program(
                name=name,
                enabled=enabled == "Y",
                days=tuple(i for i, flag in enumerate(flags) if flag == "Y"),
                start=_clock(start),
                stop=_clock(stop),
                rpm=int(rpm),
            )
        )
    return tuple(programs)


def _boundary(day: date, at: time, zone: ZoneInfo) -> tuple[datetime, datetime, str | None]:
    """Return UTC bounds and any clock uncertainty, never choosing a fold.

    For a skipped time these bounds only delimit uncertainty. Neither value
    is a valid event time, so neither can be published as a scheduled start.
    """
    wall = datetime.combine(day, at)
    early, late = sorted(
        wall.replace(tzinfo=zone, fold=fold).astimezone(UTC) for fold in (0, 1)
    )
    if early == late:
        return early, late, None
    if early.astimezone(zone).replace(tzinfo=None) == wall:
        return early, late, "ambiguous_time"
    return early, late, "nonexistent_time"


def _pump_zone(zone: str | None) -> ZoneInfo | None:
    if (
        not isinstance(zone, str)
        or len(zone) > 128
        or not _ZONE.fullmatch(zone)
        or zone.split("/", 1)[0].lower() in {"localtime", "posixrules", "posix", "right"}
    ):
        return None
    try:
        return ZoneInfo(zone)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        return None


@dataclass(frozen=True)
class _Timing:
    in_window: bool | None
    current_issue: str | None = None
    earliest_next: datetime | None = None
    next_issue: str | None = None


def _timing(program: Program, now: datetime, zone: ZoneInfo | None) -> _Timing:
    """Find this slot's current window and first possible future start."""
    if not program.enabled or not program.days:
        return _Timing(False)
    if zone is None:
        return _Timing(None)

    today = now.astimezone(zone).date()
    overnight = program.stop < program.start
    in_window = False
    current_issue = None
    # Yesterday covers a cross-midnight start. Include next week's same
    # day when today's start has already passed.
    for offset in range(-1 if overnight else 0, 8):
        day = today + timedelta(days=offset)
        if day.isoweekday() % 7 not in program.days:
            continue
        start, latest, issue = _boundary(day, program.start, zone)
        if start <= now:
            stop_day = day + timedelta(days=1) if overnight else day
            _, end, stop_issue = _boundary(stop_day, program.stop, zone)
            if now < end:
                current_issue = issue or stop_issue
                in_window = None if current_issue else True
        if latest > now:
            return _Timing(in_window, current_issue, start, issue)
    return _Timing(in_window, current_issue)


def evaluate_schedule(
    programs: tuple[Program, ...], now: datetime, zone: str | None
) -> dict:
    """Evaluate [start, stop) in the pump's zone, including overnight windows."""
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("An aware timestamp is required")
    now = now.astimezone(UTC)
    tz = _pump_zone(zone)

    rows = []
    current = []
    current_error = None
    next_start = None
    next_slots = []
    next_error = None
    for slot, program in enumerate(programs, 1):
        timing = _timing(program, now, tz)
        current_error = current_error or timing.current_issue
        if timing.in_window:
            current.append(slot)
        start = timing.earliest_next
        if start is not None:
            if next_start is None or start < next_start:
                next_start, next_slots, next_error = start, [slot], timing.next_issue
            elif start == next_start:
                next_slots.append(slot)
                next_error = next_error or timing.next_issue
        rows.append(
            {
                "slot": slot,
                "name": program.name,
                "enabled": program.enabled,
                "days": [_DAYS[i] for i in program.days],
                "start": program.start.isoformat(timespec="minutes"),
                "stop": program.stop.isoformat(timespec="minutes"),
                "rpm": program.rpm,
                "in_window": timing.in_window,
            }
        )

    if next_error:
        next_start, next_slots = None, []
    return {
        "programs": rows,
        "next_start": next_start.astimezone(tz) if next_start is not None and tz else None,
        "next_slots": next_slots,
        "in_window_slots": current if tz and not current_error else None,
        "time_status": (current_error or next_error or "ok") if tz else "timezone_unknown",
    }
