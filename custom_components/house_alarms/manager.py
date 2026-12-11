"""Alarm storage, scheduling and ringing."""

from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta
import logging
from typing import Any
import uuid

from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_track_time_change
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import (
    ALARM_FIELDS,
    CONF_DAYS_OFF_CALENDAR,
    CONF_PEOPLE,
    CONF_REPEAT,
    CONF_REPEAT_DELAY,
    CONF_ROOMS,
    CONF_SCHOOL_CALENDAR,
    CONF_TTS_ENGINE,
    CONF_WORKDAY_SENSOR,
    DEFAULT_OPTIONS,
    DOMAIN,
    EVENT_FAILED,
    EVENT_RANG,
    EVENT_SKIPPED,
    HOUSE,
    RULE_SCHOOL,
    RULE_WORK,
    SIGNAL_ALARM_ADDED,
    SIGNAL_ALARM_REMOVED,
    SIGNAL_ALARM_UPDATED,
    SIGNAL_STATE_UPDATED,
    STORAGE_KEY,
    STORAGE_VERSION,
)
from .logic import DayContext, is_due, is_dimmable, ramp_plan, skip_reason

_LOGGER = logging.getLogger(__name__)
BAD_STATES = (STATE_UNAVAILABLE, STATE_UNKNOWN, None)


class AlarmManager:
    """Owns all alarms for the config entry."""

    def __init__(self, hass: HomeAssistant, options: dict[str, Any]) -> None:
        self.hass = hass
        self.options = {**DEFAULT_OPTIONS, **(options or {})}
        self._store: Store = Store(hass, STORAGE_VERSION, STORAGE_KEY)
        self.alarms: dict[str, dict[str, Any]] = {}
        self.vacation: bool = False
        self._unsub_tick = None
        self._ringing: set[str] = set()
        self._ramps: dict[str, asyncio.Task] = {}
        # alarm_id -> (occurrence key "YYYY-MM-DDTHH:MM", skip reason or None)
        self._decisions: dict[str, tuple[str, str | None]] = {}

    # ---------------------------------------------------------------- storage
    async def async_load(self) -> None:
        data = await self._store.async_load() or {}
        self.alarms = data.get("alarms", {})
        self.vacation = bool(data.get("vacation", False))

    @callback
    def _save(self) -> None:
        self._store.async_delay_save(
            lambda: {"alarms": self.alarms, "vacation": self.vacation}, 1
        )

    async def async_flush(self) -> None:
        await self._store.async_save({"alarms": self.alarms, "vacation": self.vacation})

    # ------------------------------------------------------------- lifecycle
    @callback
    def start(self) -> None:
        self._unsub_tick = async_track_time_change(self.hass, self._tick, second=0)

    @callback
    def stop(self) -> None:
        if self._unsub_tick:
            self._unsub_tick()
            self._unsub_tick = None
        for task in self._ramps.values():
            task.cancel()
        self._ramps.clear()

    @callback
    def _tick(self, now: datetime) -> None:
        now = dt_util.as_local(now).replace(second=0, microsecond=0)
        for alarm_id, alarm in list(self.alarms.items()):
            if is_due(alarm, now) and alarm_id not in self._ringing:
                self.hass.async_create_task(self.async_ring(alarm_id, occurrence=now))
            ramp = int(alarm.get("light_ramp") or 0)
            if ramp > 0 and alarm.get("lights") and alarm_id not in self._ramps:
                occ = now + timedelta(minutes=ramp)
                if is_due(alarm, occ):
                    task = self.hass.async_create_task(self._ramp(alarm_id, occ))
                    self._ramps[alarm_id] = task
                    task.add_done_callback(lambda _t, a=alarm_id: self._ramps.pop(a, None))

    # ---------------------------------------------------------------- people
    @property
    def people(self) -> list[dict[str, Any]]:
        return list(self.options.get(CONF_PEOPLE) or [])

    def owner_name(self, owner: str) -> str:
        if owner == HOUSE:
            return "Whole home"
        for p in self.people:
            if p.get("key") == owner:
                return p.get("name") or owner
        return owner

    def owner_is_kid(self, owner: str) -> bool:
        return any(p.get("key") == owner and p.get("kid") for p in self.people)

    @property
    def rooms(self) -> dict[str, list[str]]:
        return dict(self.options.get(CONF_ROOMS) or {})

    # ------------------------------------------------------------------ CRUD
    def default_alarm(self, owner: str) -> dict[str, Any]:
        rooms = list(self.rooms)
        house = owner == HOUSE
        room = "Whole house" if house and "Whole house" in rooms else (rooms[0] if rooms else "")
        name = self.owner_name(owner)
        return {
            "owner": owner,
            "label": "New alarm",
            "time": "07:00",
            "days": [0, 1, 2, 3, 4],
            "days_off": RULE_SCHOOL if (house or self.owner_is_kid(owner)) else RULE_WORK,
            "room": room,
            "volume": 60,
            "announcement": "Attention please." if house else f"Good morning {name}, time to get up.",
            "enabled": False,
            "skip_next": False,
            "lights": [],
            "light_brightness": 100,
            "light_ramp": 0,
            "last_result": "Has not run yet",
            "created": dt_util.utcnow().isoformat(),
        }

    @callback
    def add(self, owner: str, **fields: Any) -> str:
        alarm_id = uuid.uuid4().hex[:10]
        alarm = self.default_alarm(owner)
        alarm.update({k: v for k, v in fields.items() if k in ALARM_FIELDS and v is not None})
        alarm["id"] = alarm_id
        self.alarms[alarm_id] = alarm
        self._save()
        async_dispatcher_send(self.hass, SIGNAL_ALARM_ADDED, alarm_id)
        self._state_changed()
        return alarm_id

    @callback
    def update(self, alarm_id: str, **fields: Any) -> None:
        alarm = self.alarms[alarm_id]
        for key, value in fields.items():
            if key in ALARM_FIELDS and value is not None:
                alarm[key] = value
        self._save()
        async_dispatcher_send(self.hass, SIGNAL_ALARM_UPDATED.format(alarm_id))
        self._state_changed()

    @callback
    def delete(self, alarm_id: str) -> None:
        if self.alarms.pop(alarm_id, None) is None:
            return
        self._save()
        async_dispatcher_send(self.hass, SIGNAL_ALARM_REMOVED.format(alarm_id))
        self._state_changed()

    @callback
    def set_vacation(self, on: bool) -> None:
        self.vacation = on
        self._save()
        self._state_changed()

    @callback
    def _set_result(self, alarm_id: str, text: str) -> None:
        if alarm_id in self.alarms:
            self.alarms[alarm_id]["last_result"] = text[:255]
            self._save()
            async_dispatcher_send(self.hass, SIGNAL_ALARM_UPDATED.format(alarm_id))

    @callback
    def _state_changed(self) -> None:
        async_dispatcher_send(self.hass, SIGNAL_STATE_UPDATED)

    # --------------------------------------------------------------- ringing
    async def _day_context(self, day: date | None = None) -> DayContext:
        hass = self.hass
        days_cal = self.options.get(CONF_DAYS_OFF_CALENDAR) or ""
        school_cal = self.options.get(CONF_SCHOOL_CALENDAR) or ""
        cals = [c for c in (days_cal, school_cal) if c and hass.states.get(c)]
        events: dict[str, list[str]] = {}
        if cals:
            start = dt_util.start_of_local_day(day)
            end = start + timedelta(days=1) - timedelta(seconds=1)
            try:
                resp = await hass.services.async_call(
                    "calendar",
                    "get_events",
                    {"entity_id": cals, "start_date_time": start.isoformat(), "end_date_time": end.isoformat()},
                    blocking=True,
                    return_response=True,
                )
                for ent, val in (resp or {}).items():
                    events[ent] = [e.get("summary", "") for e in (val or {}).get("events", [])]
            except Exception:  # noqa: BLE001 - calendars are best effort
                _LOGGER.warning("House Alarms: could not read calendars", exc_info=True)
        workday: bool | None = None
        sensor = self.options.get(CONF_WORKDAY_SENSOR) or ""
        if sensor and (st := hass.states.get(sensor)) and st.state in ("on", "off"):
            workday = st.state == "on"
        return DayContext(
            days_off_events=events.get(days_cal, []),
            school_events=events.get(school_cal, []),
            workday=workday,
            vacation=self.vacation,
        )

    def _targets(self, room: str) -> list[str]:
        out = []
        for ent in self.rooms.get(room, []):
            st = self.hass.states.get(ent)
            if st is not None and st.state not in BAD_STATES:
                out.append(ent)
        return out

    @staticmethod
    def _occ_key(occ: datetime) -> str:
        return occ.strftime("%Y-%m-%dT%H:%M")

    async def _decide(self, alarm_id: str, alarm: dict[str, Any], occ: datetime, cache: bool = True) -> str | None:
        """Decide (once per scheduled occurrence) whether this alarm rings; consumes skip-next."""
        key = self._occ_key(occ)
        cached = self._decisions.get(alarm_id)
        if cache and cached and cached[0] == key:
            return cached[1]
        owner = alarm.get("owner", HOUSE)
        ctx = await self._day_context(occ.date())
        reason = skip_reason(alarm, ctx, self.owner_name(owner), self.owner_is_kid(owner))
        if reason is None and alarm.get("skip_next"):
            reason = "Skip next was on"
            alarm["skip_next"] = False
            self._save()
            async_dispatcher_send(self.hass, SIGNAL_ALARM_UPDATED.format(alarm_id))
        if cache:
            self._decisions[alarm_id] = (key, reason)
        return reason

    def _light_split(self, lights: list[str]) -> tuple[list[str], list[str]]:
        dim, onoff = [], []
        for ent in lights or []:
            st = self.hass.states.get(ent)
            if st is None or st.state in BAD_STATES:
                continue
            (dim if is_dimmable(st.attributes.get("supported_color_modes")) else onoff).append(ent)
        return dim, onoff

    async def _lights_on(self, alarm: dict[str, Any]) -> list[str]:
        """Turn the alarm's lights on at full target. Returns lights switched on."""
        dim, onoff = self._light_split(alarm.get("lights", []))
        pct = max(1, min(100, int(alarm.get("light_brightness") or 100)))
        done: list[str] = []
        if dim:
            try:
                await self.hass.services.async_call(
                    "light", "turn_on", {"entity_id": dim, "brightness_pct": pct}, blocking=True
                )
                done += dim
            except Exception:  # noqa: BLE001
                _LOGGER.warning("House Alarms: could not turn on %s", dim, exc_info=True)
        if onoff:
            try:
                await self.hass.services.async_call("light", "turn_on", {"entity_id": onoff}, blocking=True)
                done += onoff
            except Exception:  # noqa: BLE001
                _LOGGER.warning("House Alarms: could not turn on %s", onoff, exc_info=True)
        return done

    async def _ramp(self, alarm_id: str, occ: datetime) -> None:
        """Gradually brighten dimmable lights so they reach target at alarm time."""
        alarm = self.alarms.get(alarm_id)
        if not alarm:
            return
        if await self._decide(alarm_id, alarm, occ):
            return  # day off: the ring at alarm time records the skip
        dim, _ = self._light_split(alarm.get("lights", []))
        if not dim:
            return
        minutes = int(alarm.get("light_ramp") or 0)
        plan = ramp_plan(int(alarm.get("light_brightness") or 100), minutes)
        start = dt_util.now()
        active = list(dim)
        for i, (offset, pct) in enumerate(plan):
            wait = (start + timedelta(seconds=offset) - dt_util.now()).total_seconds()
            if wait > 0:
                await asyncio.sleep(wait)
            alarm = self.alarms.get(alarm_id)
            if not alarm or not alarm.get("enabled"):
                return
            if i > 0:
                # someone switched a light off during the ramp: leave it alone
                active = [e for e in active if (st := self.hass.states.get(e)) and st.state == "on"]
                if not active:
                    return
            try:
                await self.hass.services.async_call(
                    "light", "turn_on", {"entity_id": active, "brightness_pct": pct, "transition": 2}, blocking=True
                )
            except Exception:  # noqa: BLE001
                _LOGGER.warning("House Alarms: ramp step failed", exc_info=True)

    async def async_ring(self, alarm_id: str, force: bool = False, occurrence: datetime | None = None) -> str:
        """Decide and ring. Returns the result text."""
        alarm = self.alarms.get(alarm_id)
        if alarm is None:
            return "unknown alarm"
        self._ringing.add(alarm_id)
        try:
            return await self._ring(
                alarm_id, alarm, force, occurrence or dt_util.now().replace(second=0, microsecond=0), scheduled=occurrence is not None
            )
        finally:
            self._ringing.discard(alarm_id)

    async def _ring(self, alarm_id: str, alarm: dict[str, Any], force: bool, occ: datetime, scheduled: bool = False) -> str:
        hass = self.hass
        stamp = dt_util.now().strftime("%a %b %-d, %-I:%M %p")
        label = alarm.get("label", "Alarm")
        owner = alarm.get("owner", HOUSE)
        base_event = {"alarm_id": alarm_id, "label": label, "owner": owner}

        if not force:
            reason = await self._decide(alarm_id, alarm, occ, cache=scheduled)
            if reason:
                text = f"{stamp} - skipped: {reason}"
                self._set_result(alarm_id, text)
                hass.bus.async_fire(EVENT_SKIPPED, {**base_event, "reason": reason})
                _LOGGER.info("House Alarms: %s skipped (%s)", label, reason)
                return text

        lit = await self._lights_on(alarm) if alarm.get("lights") else []
        lights_txt = f" + {len(lit)} light{'s' if len(lit) != 1 else ''}" if lit else ""

        room = alarm.get("room", "")
        if not room:
            text = f"{stamp} - " + (f"lights on ({len(lit)})" if lit else "FAILED: no sound and no lights") + (" (test)" if force else "")
            hass.bus.async_fire(EVENT_RANG if lit else EVENT_FAILED, {**base_event, "room": "", "lights": lit, "test": force})
            self._set_result(alarm_id, text)
            return text

        targets = self._targets(room)
        if not targets:
            text = f"{stamp} - FAILED: no speaker available in {room}{lights_txt}"
            self._set_result(alarm_id, text)
            hass.bus.async_fire(EVENT_FAILED, {**base_event, "reason": "no speaker"})
            await hass.services.async_call(
                "persistent_notification",
                "create",
                {"title": "Alarm did not ring", "message": f"{label} ({self.owner_name(owner)}): no speaker available in {room}."},
                blocking=False,
            )
            return text

        volume = max(1, min(100, int(alarm.get("volume", 60)))) / 100
        try:
            await hass.services.async_call(
                "media_player", "volume_set", {"entity_id": targets, "volume_level": volume}, blocking=True
            )
        except Exception:  # noqa: BLE001
            _LOGGER.warning("House Alarms: volume_set failed for %s", targets, exc_info=True)

        engine = self.options.get(CONF_TTS_ENGINE) or ""
        message = alarm.get("announcement") or label
        errors = 0
        repeat = max(1, int(self.options.get(CONF_REPEAT, 2)))
        delay = max(0, int(self.options.get(CONF_REPEAT_DELAY, 8)))
        for i in range(repeat):
            try:
                await hass.services.async_call(
                    "tts",
                    "speak",
                    {"entity_id": engine, "media_player_entity_id": targets, "message": message, "cache": True},
                    blocking=True,
                )
            except Exception:  # noqa: BLE001
                errors += 1
                _LOGGER.warning("House Alarms: tts.speak failed", exc_info=True)
            if i < repeat - 1 and delay:
                await asyncio.sleep(delay)

        if errors == repeat:
            text = f"{stamp} - FAILED: speakers in {room} did not accept the announcement{lights_txt}"
            hass.bus.async_fire(EVENT_FAILED, {**base_event, "reason": "tts failed"})
        else:
            text = f"{stamp} - rang in {room}{lights_txt}" + (" (test)" if force else "")
            hass.bus.async_fire(EVENT_RANG, {**base_event, "room": room, "targets": targets, "lights": lit, "test": force})
        self._set_result(alarm_id, text)
        return text
