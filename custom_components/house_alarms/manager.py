"""Alarm storage, scheduling and ringing."""

from __future__ import annotations

import asyncio
from datetime import date, datetime, timedelta
import logging
from typing import Any
import uuid

from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_send
from homeassistant.helpers.event import async_call_later, async_track_time_change
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import (
    ALARM_FIELDS,
    CONF_DAYS_OFF_CALENDAR,
    CONF_OVERRIDE_DND,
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
from .logic import DayContext, is_due, is_dimmable, music_command, normalize_lights, ramp_plan, skip_reason

_LOGGER = logging.getLogger(__name__)
BAD_STATES = (STATE_UNAVAILABLE, STATE_UNKNOWN, None)
MUSIC_PLAY_LEAD = 2.5  # seconds the music request is sent ahead of the music volume change
# Alexa Media Player holds TTS ~1.5 s but sends music requests at once: a music request sent sooner
# than this after the announcement reaches Amazon first and the spoken announcement is dropped.
MIN_MUSIC_REQUEST_DELAY = 4.0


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
        self._ramps: dict[tuple[str, str], asyncio.Task] = {}
        # alarm_id -> (occurrence key "YYYY-MM-DDTHH:MM", skip reason or None)
        self._decisions: dict[str, tuple[str, str | None]] = {}

    # ---------------------------------------------------------------- storage
    async def async_load(self) -> None:
        data = await self._store.async_load() or {}
        self.alarms = data.get("alarms", {})
        for a in self.alarms.values():  # migrate v0.2 light format
            a["lights"] = normalize_lights(a.get("lights"), a.pop("light_brightness", 100), a.pop("light_ramp", 0))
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
            for light in alarm.get("lights") or []:
                key = (alarm_id, light["entity_id"])
                if key in self._ramps:
                    continue
                occ = now - timedelta(minutes=int(light.get("offset", 0)))
                if is_due(alarm, occ):
                    task = self.hass.async_create_task(self._run_light(alarm_id, dict(light), occ))
                    self._ramps[key] = task
                    task.add_done_callback(lambda _t, k=key: self._ramps.pop(k, None))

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

    def owner_names(self, owner: str) -> list[str]:
        for p in self.people:
            if p.get("key") == owner:
                return [p.get("name") or owner, *(p.get("aliases") or [])]
        return [owner]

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
            "music": "",
            "music_minutes": 30,
            "music_volume": 40,
            "last_result": "Has not run yet",
            "created": dt_util.utcnow().isoformat(),
        }

    @callback
    def add(self, owner: str, **fields: Any) -> str:
        alarm_id = uuid.uuid4().hex[:10]
        alarm = self.default_alarm(owner)
        alarm.update({k: v for k, v in fields.items() if k in ALARM_FIELDS and v is not None})
        alarm["lights"] = normalize_lights(alarm.get("lights"))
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
                alarm[key] = normalize_lights(value) if key == "lights" else value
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

    def _dnd_switches_on(self, media_players: list[str]) -> list[str]:
        """Alexa 'Do not disturb' switches (same device) that are currently on."""
        reg = er.async_get(self.hass)
        devices = {e.device_id for t in media_players if (e := reg.async_get(t)) and e.device_id}
        out = []
        for ent in reg.entities.values():
            if (
                ent.device_id in devices
                and ent.platform == "alexa_media"
                and ent.domain == "switch"
                and ent.entity_id.endswith("do_not_disturb")
                and (st := self.hass.states.get(ent.entity_id))
                and st.state == "on"
            ):
                out.append(ent.entity_id)
        return out

    async def _switch(self, entities: list[str], on: bool) -> None:
        if not entities:
            return
        try:
            await self.hass.services.async_call(
                "switch", "turn_on" if on else "turn_off", {"entity_id": entities}, blocking=True
            )
        except Exception:  # noqa: BLE001
            _LOGGER.warning("House Alarms: could not switch %s", entities, exc_info=True)

    @staticmethod
    def _alexa_speech_seconds(text: str) -> float:
        """Generous estimate of how long until an Echo has finished saying `text`."""
        words = len(str(text).split())
        # ~1.5 s Alexa Media Player queue + ~2 s Amazon latency + speech at ~2.8 words/s
        return min(30.0, 1.5 + words / 6.0)

    async def _play_music(
        self, alarm: dict[str, Any], echos: list[str], test: bool = False, play_lead: float = 0.0
    ) -> str:
        """Ask the room's Echos to play music (as if spoken to them); stop after N minutes."""
        request = str(alarm.get("music") or "").strip()
        if not request:
            return ""
        if not echos:
            _LOGGER.warning("House Alarms: music needs an Echo in the room; none available")
            return " + music skipped (no Echo in room)"
        command = music_command(request)
        if not command:
            return ""
        mvol = max(1, min(100, int(alarm.get("music_volume") or alarm.get("volume") or 40))) / 100

        async def _set_volume() -> None:
            try:
                await self.hass.services.async_call(
                    "media_player", "volume_set", {"entity_id": echos, "volume_level": mvol}, blocking=True
                )
            except Exception:  # noqa: BLE001
                _LOGGER.warning("House Alarms: could not set music volume", exc_info=True)

        async def _request_play() -> list[str]:
            ok = []
            for echo in echos:
                try:
                    await self.hass.services.async_call(
                        "media_player",
                        "play_media",
                        {"entity_id": echo, "media_content_type": "custom", "media_content_id": command},
                        blocking=True,
                    )
                    ok.append(echo)
                except Exception:  # noqa: BLE001
                    _LOGGER.warning("House Alarms: music request failed on %s", echo, exc_info=True)
            return ok

        # A music request takes ~6 s to start, while a volume change lands in ~2-3 s
        # (Alexa Media Player queues it ~1.5 s). With play_lead > 0 the music is requested
        # that many seconds *before* the volume change, which still lands first.
        if play_lead > 0:
            played = await _request_play()
            await asyncio.sleep(play_lead)
            await _set_volume()
        else:
            await _set_volume()
            await asyncio.sleep(0.5)
            played = await _request_play()
        if not played:
            return " + music failed"
        # Alexa can reset the level when a new stream starts; apply it again once playing
        @callback
        def _again(_now) -> None:
            self.hass.async_create_task(_set_volume())

        async_call_later(self.hass, 8, _again)
        minutes = 0.5 if test else int(alarm.get("music_minutes") or 0)
        if minutes > 0:

            @callback
            def _stop(_now) -> None:
                self.hass.async_create_task(
                    self.hass.services.async_call("media_player", "media_pause", {"entity_id": played}, blocking=False)
                )

            async_call_later(self.hass, minutes * 60, _stop)
        return " + music"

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
        reason = skip_reason(alarm, ctx, self.owner_names(owner), self.owner_is_kid(owner))
        if reason is None and alarm.get("skip_next"):
            reason = "Skip next was on"
            alarm["skip_next"] = False
            self._save()
            async_dispatcher_send(self.hass, SIGNAL_ALARM_UPDATED.format(alarm_id))
        if cache:
            self._decisions[alarm_id] = (key, reason)
        return reason

    def _is_dimmable(self, entity_id: str) -> bool | None:
        st = self.hass.states.get(entity_id)
        if st is None or st.state in BAD_STATES:
            return None
        return is_dimmable(st.attributes.get("supported_color_modes"))

    async def _light_set(self, entity_id: str, pct: int | None, transition: float | None = None) -> None:
        data: dict[str, Any] = {"entity_id": [entity_id]}
        if pct is not None:
            data["brightness_pct"] = pct
        if transition:
            data["transition"] = transition
        try:
            await self.hass.services.async_call("light", "turn_on", data, blocking=True)
        except Exception:  # noqa: BLE001
            _LOGGER.warning("House Alarms: could not turn on %s", entity_id, exc_info=True)

    async def _lights_now(self, alarm: dict[str, Any]) -> list[str]:
        """Test: run every light's sequence right now (ignoring its start offset)."""
        started = []
        for light in alarm.get("lights") or []:
            if self._is_dimmable(light["entity_id"]) is None:
                continue
            self.hass.async_create_task(self._light_sequence(alarm["id"], dict(light), test=True))
            started.append(light["entity_id"])
        return started

    async def _light_off(self, entity_id: str) -> None:
        try:
            await self.hass.services.async_call("light", "turn_off", {"entity_id": [entity_id]}, blocking=True)
        except Exception:  # noqa: BLE001
            _LOGGER.warning("House Alarms: could not turn off %s", entity_id, exc_info=True)

    async def _run_light(self, alarm_id: str, light: dict[str, Any], occ: datetime) -> None:
        """At the light's start time: jump to its start level (even if it was on),
        then fade to the target over `duration` minutes. On/off lights: start state,
        then on after `duration`."""
        alarm = self.alarms.get(alarm_id)
        if not alarm or await self._decide(alarm_id, alarm, occ):
            return  # deleted, or a day off (the ring records the skip)
        await self._light_sequence(alarm_id, light)

    async def _light_sequence(self, alarm_id: str, light: dict[str, Any], test: bool = False) -> None:
        ent = light["entity_id"]
        dim = self._is_dimmable(ent)
        if dim is None:
            _LOGGER.warning("House Alarms: light %s is unavailable", ent)
            return
        start_pct = int(light.get("start_brightness", 0))
        duration = int(light.get("duration", 0))
        if dim:
            plan = ramp_plan(light["brightness"], duration, start_pct)
        else:
            # on/off: start state now, on at the end (a blink when it was on and start is off)
            plan = [(0, start_pct)] + ([(max(2, duration * 60), 100)] if start_pct == 0 else [])
        t0 = dt_util.now()
        last_on_at: datetime | None = None
        for offset, pct in plan:
            wait = (t0 + timedelta(seconds=offset) - dt_util.now()).total_seconds()
            if wait > 0:
                await asyncio.sleep(wait)
            alarm = self.alarms.get(alarm_id)
            if not alarm or (not test and not alarm.get("enabled")):
                return
            # someone switched it off during the fade (not our own "start off"): leave it off
            if last_on_at and (dt_util.now() - last_on_at).total_seconds() > 5:
                if (st := self.hass.states.get(ent)) and st.state == "off":
                    return
            if pct <= 0:
                await self._light_off(ent)
                last_on_at = None
            else:
                await self._light_set(ent, pct if dim else None, 1 if dim and offset else None)
                last_on_at = last_on_at or dt_util.now()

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

        if force:
            lit = await self._lights_now(alarm)
        else:
            lit = [l["entity_id"] for l in alarm.get("lights") or [] if self._is_dimmable(l["entity_id"]) is not None]
        lights_txt = f" + {len(lit)} light{'s' if len(lit) != 1 else ''}" if lit else ""

        room = alarm.get("room", "")
        if not room:
            text = f"{stamp} - " + (f"lights ({len(lit)})" if lit else "FAILED: no sound and no lights") + (" (test)" if force else "")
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
        reg = er.async_get(hass)
        alexa = [t for t in targets if (e := reg.async_get(t)) and e.platform == "alexa_media"]
        others = [t for t in targets if t not in alexa]
        dnd = self._dnd_switches_on(alexa) if alexa and self.options.get(CONF_OVERRIDE_DND, True) else []
        if dnd:
            _LOGGER.info("House Alarms: pausing Do Not Disturb on %s", dnd)
            await self._switch(dnd, False)
            await asyncio.sleep(2)
        repeat = max(1, int(self.options.get(CONF_REPEAT, 2)))
        delay = max(0, int(self.options.get(CONF_REPEAT_DELAY, 8)))
        errors = 0
        alexa_ok = False
        try:
            if alexa:
                # Echo devices can't play TTS audio URLs; Alexa speaks the text itself. Send all
                # repeats as ONE message: separate messages arrive late and overlap what follows.
                spoken = " ... ".join([str(message)] * repeat)
                try:
                    await hass.services.async_call(
                        "notify", "alexa_media", {"message": spoken, "target": alexa, "data": {"type": "tts"}}, blocking=True
                    )
                    alexa_ok = True
                except Exception:  # noqa: BLE001
                    _LOGGER.warning("House Alarms: Alexa announcement failed for %s", alexa, exc_info=True)
            for i in range(repeat):
                ok = alexa_ok
                if others:
                    try:
                        await hass.services.async_call(
                            "tts",
                            "speak",
                            {"entity_id": engine, "media_player_entity_id": others, "message": message, "cache": True},
                            blocking=True,
                        )
                        ok = True
                    except Exception:  # noqa: BLE001
                        _LOGGER.warning("House Alarms: tts.speak failed for %s", others, exc_info=True)
                if not ok:
                    errors += 1
                if others and i < repeat - 1 and delay:
                    await asyncio.sleep(delay)
            if alexa:
                # HA can't see when an Echo has finished talking: wait for the queue (~1.5 s),
                # Amazon's delay and the speech itself before the music volume changes.
                wait = self._alexa_speech_seconds(spoken)
                lead = MUSIC_PLAY_LEAD if alarm.get("music") else 0.0
                await asyncio.sleep(max(MIN_MUSIC_REQUEST_DELAY if lead else 0.0, wait - lead))
            music_txt = ""
            if alarm.get("music"):
                music_txt = await self._play_music(alarm, alexa, test=force, play_lead=MUSIC_PLAY_LEAD if alexa else 0.0)
        finally:
            if dnd:
                await self._switch(dnd, True)

        if errors == repeat:
            text = f"{stamp} - FAILED: speakers in {room} did not accept the announcement{lights_txt}"
            hass.bus.async_fire(EVENT_FAILED, {**base_event, "reason": "tts failed"})
        else:
            text = f"{stamp} - rang in {room}{lights_txt}{music_txt}" + (" (test)" if force else "")
            hass.bus.async_fire(EVENT_RANG, {**base_event, "room": room, "targets": targets, "lights": lit, "test": force})
        self._set_result(alarm_id, text)
        return text
