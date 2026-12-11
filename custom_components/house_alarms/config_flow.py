"""Config + options flow for House Alarms."""

from __future__ import annotations

import re
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.core import callback
from homeassistant.helpers import selector

from .const import (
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
    HOUSE,
)


def _schema(d: dict[str, Any]) -> vol.Schema:
    def opt(key):
        v = d.get(key)
        return vol.Optional(key, description={"suggested_value": v}) if v not in (None, "") else vol.Optional(key)

    return vol.Schema(
        {
            vol.Optional(CONF_PEOPLE, default=d.get(CONF_PEOPLE, [])): selector.ObjectSelector(),
            vol.Optional(CONF_ROOMS, default=d.get(CONF_ROOMS, {})): selector.ObjectSelector(),
            opt(CONF_TTS_ENGINE): selector.EntitySelector(selector.EntitySelectorConfig(domain="tts")),
            opt(CONF_DAYS_OFF_CALENDAR): selector.EntitySelector(selector.EntitySelectorConfig(domain="calendar")),
            opt(CONF_SCHOOL_CALENDAR): selector.EntitySelector(selector.EntitySelectorConfig(domain="calendar")),
            opt(CONF_WORKDAY_SENSOR): selector.EntitySelector(selector.EntitySelectorConfig(domain="binary_sensor")),
            vol.Optional(CONF_REPEAT, default=d.get(CONF_REPEAT, 2)): selector.NumberSelector(
                selector.NumberSelectorConfig(min=1, max=10, mode=selector.NumberSelectorMode.BOX)
            ),
            vol.Optional(CONF_REPEAT_DELAY, default=d.get(CONF_REPEAT_DELAY, 8)): selector.NumberSelector(
                selector.NumberSelectorConfig(min=0, max=120, unit_of_measurement="s", mode=selector.NumberSelectorMode.BOX)
            ),
            vol.Optional(CONF_OVERRIDE_DND, default=d.get(CONF_OVERRIDE_DND, True)): selector.BooleanSelector(),
        }
    )


def _normalize(user_input: dict[str, Any]) -> tuple[dict[str, Any], dict[str, str]]:
    errors: dict[str, str] = {}
    out = {**DEFAULT_OPTIONS, **user_input}
    people = []
    raw = out.get(CONF_PEOPLE) or []
    if not isinstance(raw, list):
        errors[CONF_PEOPLE] = "people_format"
    else:
        for p in raw:
            if isinstance(p, str):
                p = {"name": p}
            if not isinstance(p, dict) or not p.get("name"):
                errors[CONF_PEOPLE] = "people_format"
                break
            key = p.get("key") or re.sub(r"[^a-z0-9]+", "_", p["name"].lower()).strip("_")
            if key == HOUSE:
                errors[CONF_PEOPLE] = "people_format"
                break
            entry = {"key": key, "name": p["name"], "kid": bool(p.get("kid", False))}
            if p.get("aliases"):
                entry["aliases"] = [str(a) for a in (p["aliases"] if isinstance(p["aliases"], list) else [p["aliases"]])]
            people.append(entry)
    rooms = out.get(CONF_ROOMS) or {}
    if not isinstance(rooms, dict) or not all(isinstance(v, list) for v in rooms.values()):
        errors[CONF_ROOMS] = "rooms_format"
    out[CONF_PEOPLE] = people
    out[CONF_ROOMS] = rooms
    out[CONF_REPEAT] = int(out.get(CONF_REPEAT) or 2)
    out[CONF_REPEAT_DELAY] = int(out.get(CONF_REPEAT_DELAY) or 0)
    out[CONF_OVERRIDE_DND] = bool(out.get(CONF_OVERRIDE_DND, True))
    for k in (CONF_TTS_ENGINE, CONF_DAYS_OFF_CALENDAR, CONF_SCHOOL_CALENDAR, CONF_WORKDAY_SENSOR):
        out[k] = out.get(k) or ""
    return out, errors


class HouseAlarmsConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if self._async_current_entries():
            return self.async_abort(reason="single_instance_allowed")
        errors: dict[str, str] = {}
        if user_input is not None:
            opts, errors = _normalize(user_input)
            if not errors:
                return self.async_create_entry(title="House Alarms", data={}, options=opts)
        return self.async_show_form(step_id="user", data_schema=_schema(user_input or DEFAULT_OPTIONS), errors=errors)

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return HouseAlarmsOptionsFlow()


class HouseAlarmsOptionsFlow(OptionsFlow):
    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            opts, errors = _normalize(user_input)
            if not errors:
                return self.async_create_entry(data=opts)
        current = {**DEFAULT_OPTIONS, **self.config_entry.options}
        return self.async_show_form(step_id="init", data_schema=_schema(user_input or current), errors=errors)
