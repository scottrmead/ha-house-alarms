"""Switches: Enabled + Skip next per alarm, and a global House vacation switch."""

from __future__ import annotations

from typing import Any

from homeassistant.components.switch import SwitchEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN, SIGNAL_ALARM_ADDED, SIGNAL_STATE_UPDATED, VERSION
from .entity import AlarmEntity
from .manager import AlarmManager


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry, add: AddEntitiesCallback) -> None:
    mgr: AlarmManager = hass.data[DOMAIN]
    ents: list = [VacationSwitch(mgr, entry)]
    for a in mgr.alarms:
        ents += [FlagSwitch(mgr, a, "enabled"), FlagSwitch(mgr, a, "skip_next")]
    add(ents)

    @callback
    def _added(alarm_id: str) -> None:
        add([FlagSwitch(mgr, alarm_id, "enabled"), FlagSwitch(mgr, alarm_id, "skip_next")])

    entry.async_on_unload(async_dispatcher_connect(hass, SIGNAL_ALARM_ADDED, _added))


class FlagSwitch(AlarmEntity, SwitchEntity):
    def __init__(self, mgr: AlarmManager, alarm_id: str, flag: str) -> None:
        super().__init__(mgr, alarm_id, flag)
        self.flag = flag
        self._attr_icon = "mdi:alarm-check" if flag == "enabled" else "mdi:alarm-off"

    @property
    def is_on(self) -> bool:
        return bool(self.alarm.get(self.flag))

    async def async_turn_on(self, **kwargs: Any) -> None:
        self.mgr.update(self.alarm_id, **{self.flag: True})

    async def async_turn_off(self, **kwargs: Any) -> None:
        self.mgr.update(self.alarm_id, **{self.flag: False})


class VacationSwitch(SwitchEntity):
    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_translation_key = "vacation"
    _attr_icon = "mdi:palm-tree"

    def __init__(self, mgr: AlarmManager, entry: ConfigEntry) -> None:
        self.mgr = mgr
        self._attr_unique_id = f"{entry.entry_id}_vacation"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, "hub")}, name="House Alarms", manufacturer="House Alarms", sw_version=VERSION)

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(async_dispatcher_connect(self.hass, SIGNAL_STATE_UPDATED, self.async_write_ha_state))

    @property
    def is_on(self) -> bool:
        return self.mgr.vacation

    async def async_turn_on(self, **kwargs: Any) -> None:
        self.mgr.set_vacation(True)

    async def async_turn_off(self, **kwargs: Any) -> None:
        self.mgr.set_vacation(False)
