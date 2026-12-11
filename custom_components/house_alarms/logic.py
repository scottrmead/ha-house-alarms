"""Pure decision logic for House Alarms (no Home Assistant imports, easy to test)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
import re

from .const import (
    DAYS_OFF_SCHOOL_RE,
    HOUSE,
    HOUSE_OFF_RE,
    KIDS_OFF_RE,
    RULE_NEVER,
    RULE_SCHOOL,
    SCHOOL_CAL_RE,
)


@dataclass
class DayContext:
    """Everything known about 'today' when an alarm fires."""

    days_off_events: list[str]  # summaries from the household Days Off calendar
    school_events: list[str]  # summaries from the school district calendar
    workday: bool | None  # None = no workday sensor configured / unknown
    vacation: bool = False


def _first(pattern: str, events: list[str]) -> str | None:
    rx = re.compile(pattern, re.IGNORECASE)
    for ev in events:
        if rx.search(ev or ""):
            return ev
    return None


def _name_match(name: str, events: list[str]) -> str | None:
    if not name:
        return None
    rx = re.compile(r"\b" + re.escape(name) + r"\b", re.IGNORECASE)
    for ev in events:
        if rx.search(ev or ""):
            return ev
    return None


def skip_reason(
    alarm: dict,
    ctx: DayContext,
    owner_name: str | None,
    owner_is_kid: bool,
) -> str | None:
    """Return why this alarm should NOT ring today, or None to ring.

    Order matters: vacation and calendar reasons come first so that a
    pending "skip next" is only used up on a day the alarm would really ring.
    The caller handles "skip next" itself (it needs to clear the flag).
    """
    if ctx.vacation:
        return "House vacation mode is on"
    rule = alarm.get("days_off", RULE_SCHOOL)
    if rule == RULE_NEVER:
        return None
    if ev := _first(HOUSE_OFF_RE, ctx.days_off_events):
        return f"Days Off: {ev}"
    if alarm.get("owner") != HOUSE:
        if ev := _name_match(owner_name or "", ctx.days_off_events):
            return f"Days Off: {ev}"
        if owner_is_kid and (ev := _first(KIDS_OFF_RE, ctx.days_off_events)):
            return f"Days Off: {ev}"
    if rule == RULE_SCHOOL:
        if ev := _first(DAYS_OFF_SCHOOL_RE, ctx.days_off_events):
            return f"Days Off: {ev}"
        if ev := _first(SCHOOL_CAL_RE, ctx.school_events):
            return f"School: {ev}"
    if ctx.workday is False:
        return "Weekend/holiday"
    return None


def parse_time(value: str) -> tuple[int, int]:
    hh, mm = value.split(":")[:2]
    return int(hh), int(mm)


def next_ring(alarm: dict, now: datetime) -> datetime | None:
    """Next datetime (tz of `now`) this alarm is scheduled, ignoring calendars."""
    if not alarm.get("enabled") or not alarm.get("days"):
        return None
    hh, mm = parse_time(alarm["time"])
    days = set(alarm["days"])
    for offset in range(0, 8):
        day = (now + timedelta(days=offset)).date()
        cand = now.replace(
            year=day.year, month=day.month, day=day.day, hour=hh, minute=mm, second=0, microsecond=0
        )
        if cand.weekday() in days and cand > now:
            return cand
    return None


def is_due(alarm: dict, now: datetime) -> bool:
    """True if the alarm is scheduled for this exact minute."""
    if not alarm.get("enabled"):
        return False
    hh, mm = parse_time(alarm["time"])
    return now.hour == hh and now.minute == mm and now.weekday() in set(alarm.get("days", []))


def is_dimmable(supported_color_modes) -> bool:
    """A light is dimmable unless it only supports on/off."""
    modes = set(supported_color_modes or [])
    return bool(modes - {"onoff"})


def ramp_plan(target_pct: int, ramp_minutes: int, step_seconds: int = 30) -> list[tuple[int, int]]:
    """[(seconds_from_ramp_start, brightness_pct), ...] ending at target at ramp end."""
    total = max(0, int(ramp_minutes)) * 60
    target = max(1, min(100, int(target_pct)))
    if total <= 0:
        return [(0, target)]
    steps = max(1, min(120, total // step_seconds))
    interval = total / steps
    out, last = [], 0
    for i in range(0, steps + 1):
        pct = max(1, round(target * i / steps))
        if pct != last or i == steps:
            out.append((round(i * interval), pct))
            last = pct
    return out


def normalize_lights(lights, default_brightness: int = 100, default_ramp: int = 0) -> list[dict]:
    """Accept entity ids or dicts; return [{"entity_id","offset","brightness","duration"}]."""
    out, seen = [], set()
    for item in lights or []:
        if isinstance(item, str):
            item = {"entity_id": item, "offset": -int(default_ramp or 0), "brightness": default_brightness,
                    "duration": int(default_ramp or 0)}
        ent = item.get("entity_id")
        if not ent or ent in seen:
            continue
        seen.add(ent)
        out.append({
            "entity_id": ent,
            "offset": int(item.get("offset", 0) or 0),
            "brightness": max(1, min(100, int(item.get("brightness", 100) or 100))),
            "duration": max(0, int(item.get("duration", 0) or 0)),
        })
    return out
