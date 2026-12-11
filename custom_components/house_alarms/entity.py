"""Shared entity helpers."""

from __future__ import annotations

from homeassistant.core import callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity import Entity
import homeassistant.helpers.entity_registry as er

from .const import DOMAIN, SIGNAL_ALARM_REMOVED, SIGNAL_ALARM_UPDATED
from .manager import AlarmManager


class AlarmEntity(Entity):
    """Entity bound to one alarm (one device per alarm)."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, mgr: AlarmManager, alarm_id: str, key: str) -> None:
        self.mgr = mgr
        self.alarm_id = alarm_id
        self._attr_unique_id = f"{alarm_id}_{key}"
        self._attr_translation_key = key
        alarm = mgr.alarms[alarm_id]
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, alarm_id)},
            name=f"Alarm: {alarm.get('label', 'Alarm')}",
            manufacturer="House Alarms",
            model=mgr.owner_name(alarm.get("owner", "")),
        )

    @property
    def alarm(self) -> dict:
        return self.mgr.alarms.get(self.alarm_id, {})

    @property
    def available(self) -> bool:
        return self.alarm_id in self.mgr.alarms

    async def async_added_to_hass(self) -> None:
        self.async_on_remove(
            async_dispatcher_connect(self.hass, SIGNAL_ALARM_UPDATED.format(self.alarm_id), self._updated)
        )
        self.async_on_remove(
            async_dispatcher_connect(self.hass, SIGNAL_ALARM_REMOVED.format(self.alarm_id), self._removed)
        )

    @callback
    def _updated(self) -> None:
        from homeassistant.helpers import device_registry as dr

        dreg = dr.async_get(self.hass)
        name = f"Alarm: {self.alarm.get('label', 'Alarm')}"
        if (dev := dreg.async_get_device(identifiers={(DOMAIN, self.alarm_id)})) and dev.name != name:
            dreg.async_update_device(dev.id, name=name)
        self.async_write_ha_state()

    async def _removed(self) -> None:
        reg = er.async_get(self.hass)
        if self.registry_entry:
            reg.async_remove(self.entity_id)
        else:
            await self.async_remove(force_remove=True)
        # drop the device once its entities are gone
        from homeassistant.helpers import device_registry as dr

        dreg = dr.async_get(self.hass)
        if (dev := dreg.async_get_device(identifiers={(DOMAIN, self.alarm_id)})) and not er.async_entries_for_device(
            reg, dev.id, include_disabled_entities=True
        ):
            dreg.async_remove_device(dev.id)
