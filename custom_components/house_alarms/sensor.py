"""Sensors: one 'next ring' sensor per alarm + one summary sensor for the card."""

from __future__ import annotations

from datetime import datetime

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.event import async_track_time_change
from homeassistant.util import dt as dt_util

from .const import DOMAIN, HOUSE, RULES, SIGNAL_ALARM_ADDED, SIGNAL_STATE_UPDATED, VERSION
from .entity import AlarmEntity
from .logic import next_ring
from .manager import AlarmManager


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, add: AddEntitiesCallback) -> None:
    mgr: AlarmManager = hass.data[DOMAIN]
    add([SummarySensor(mgr, entry)] + [NextRingSensor(mgr, a) for a in mgr.alarms])

    @callback
    def _added(alarm_id: str) -> None:
        add([NextRingSensor(mgr, alarm_id)])

    entry.async_on_unload(async_dispatcher_connect(hass, SIGNAL_ALARM_ADDED, _added))


class NextRingSensor(AlarmEntity, SensorEntity):
    """When the alarm is next scheduled; attributes carry the full alarm for the card."""

    _attr_device_class = SensorDeviceClass.TIMESTAMP
    _attr_icon = "mdi:alarm"

    def __init__(self, mgr: AlarmManager, alarm_id: str) -> None:
        super().__init__(mgr, alarm_id, "next_ring")

    async def async_added_to_hass(self) -> None:
        await super().async_added_to_hass()
        self.async_on_remove(async_track_time_change(self.hass, self._minute, second=2))

    @callback
    def _minute(self, _now: datetime) -> None:
        self.async_write_ha_state()

    @property
    def native_value(self) -> datetime | None:
        return next_ring(self.alarm, dt_util.now()) if self.alarm else None

    @property
    def extra_state_attributes(self) -> dict:
        a = self.alarm
        return {
            "house_alarms_id": self.alarm_id,
            "owner": a.get("owner"),
            "owner_name": self.mgr.owner_name(a.get("owner", "")),
            "label": a.get("label"),
            "time": a.get("time"),
            "days": a.get("days", []),
            "days_off": a.get("days_off"),
            "room": a.get("room"),
            "volume": a.get("volume"),
            "announcement": a.get("announcement"),
            "enabled": a.get("enabled", False),
            "skip_next": a.get("skip_next", False),
            "lights": a.get("lights", []),
            "music": a.get("music", ""),
            "music_minutes": a.get("music_minutes", 30),
            "music_volume": a.get("music_volume", 40),
            "last_result": a.get("last_result"),
            "created": a.get("created"),
        }


class SummarySensor(SensorEntity):
    """Number of alarms; attributes describe people/rooms for the dashboard card."""

    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_translation_key = "summary"
    _attr_icon = "mdi:alarm-multiple"

    def __init__(self, mgr: AlarmManager, entry: ConfigEntry) -> None:
        self.mgr = mgr
        self._attr_unique_id = f"{entry.entry_id}_summary"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, "hub")}, name="House Alarms", manufacturer="House Alarms", sw_version=VERSION)

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(async_dispatcher_connect(self.hass, SIGNAL_STATE_UPDATED, self.async_write_ha_state))

    @property
    def native_value(self) -> int:
        return len(self.mgr.alarms)

    @property
    def extra_state_attributes(self) -> dict:
        return {
            "house_alarms_summary": True,
            "owners": [{"key": HOUSE, "name": "Whole home", "kid": False}]
            + [{"key": p.get("key"), "name": p.get("name"), "kid": bool(p.get("kid"))} for p in self.mgr.people],
            "rooms": list(self.mgr.rooms),
            "rules": RULES,
            "vacation": self.mgr.vacation,
            "version": VERSION,
        }
