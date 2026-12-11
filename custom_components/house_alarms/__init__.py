"""House Alarms: house-wide and per-person alarms with calendar-aware days off."""

from __future__ import annotations

import logging
from pathlib import Path
import re

import voluptuous as vol

from homeassistant.components.frontend import add_extra_js_url
from homeassistant.components.http import StaticPathConfig
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant, ServiceCall, ServiceResponse, SupportsResponse
from homeassistant.exceptions import ServiceValidationError
import homeassistant.helpers.config_validation as cv
from homeassistant.helpers.typing import ConfigType

from .const import CARD_FILE, DOMAIN, FRONTEND_URL, HOUSE, MAX_LIGHT_MINUTES, RULES, VERSION
from .manager import AlarmManager

_LOGGER = logging.getLogger(__name__)
PLATFORMS = [Platform.SENSOR, Platform.SWITCH]
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

TIME_RE = re.compile(r"^([01]?\d|2[0-3]):[0-5]\d(:[0-5]\d)?$")


def _time(value):
    value = str(value)
    if not TIME_RE.match(value):
        raise vol.Invalid("time must be HH:MM")
    hh, mm = value.split(":")[:2]
    return f"{int(hh):02d}:{int(mm):02d}"


def _days(value):
    if isinstance(value, str):
        value = [v for v in re.split(r"[,\s]+", value) if v]
    out = sorted({int(v) for v in value})
    if any(d < 0 or d > 6 for d in out):
        raise vol.Invalid("days are 0 (Mon) .. 6 (Sun)")
    return out


LIGHT_SCHEMA = vol.Schema(
    {
        vol.Required("entity_id"): cv.entity_domain("light"),
        vol.Optional("offset", default=0): vol.All(vol.Coerce(int), vol.Range(min=-MAX_LIGHT_MINUTES, max=MAX_LIGHT_MINUTES)),
        vol.Optional("brightness", default=100): vol.All(vol.Coerce(int), vol.Range(min=1, max=100)),
        vol.Optional("duration", default=0): vol.All(vol.Coerce(int), vol.Range(min=0, max=MAX_LIGHT_MINUTES)),
        vol.Optional("start_brightness", default=0): vol.All(vol.Coerce(int), vol.Range(min=0, max=100)),
    }
)

FIELDS = {
    vol.Optional("label"): vol.All(cv.string, vol.Length(min=1, max=60)),
    vol.Optional("time"): _time,
    vol.Optional("days"): _days,
    vol.Optional("days_off"): vol.In(RULES),
    vol.Optional("room"): cv.string,
    vol.Optional("volume"): vol.All(vol.Coerce(int), vol.Range(min=1, max=100)),
    vol.Optional("announcement"): vol.All(cv.string, vol.Length(max=255)),
    vol.Optional("enabled"): cv.boolean,
    vol.Optional("skip_next"): cv.boolean,
    vol.Optional("lights"): vol.All(cv.ensure_list, [vol.Any(cv.entity_domain("light"), LIGHT_SCHEMA)]),
    vol.Optional("music"): vol.All(cv.string, vol.Length(max=200)),
    vol.Optional("music_minutes"): vol.All(vol.Coerce(int), vol.Range(min=0, max=240)),
    vol.Optional("music_volume"): vol.All(vol.Coerce(int), vol.Range(min=1, max=100)),
}
ADD_SCHEMA = vol.Schema({vol.Required("owner"): cv.string, **FIELDS})
UPDATE_SCHEMA = vol.Schema({vol.Required("alarm_id"): cv.string, **FIELDS})
ID_SCHEMA = vol.Schema({vol.Required("alarm_id"): cv.string})
RING_SCHEMA = vol.Schema({vol.Required("alarm_id"): cv.string, vol.Optional("force", default=False): cv.boolean})
VACATION_SCHEMA = vol.Schema({vol.Required("on"): cv.boolean})


async def _async_register_resource(hass: HomeAssistant) -> bool:
    """Add/refresh the card as a Lovelace dashboard resource (storage mode).

    Dashboards fetch their resources when they load, so the card is available even if a
    browser page was opened while Home Assistant was still starting up.
    """
    url = f"{FRONTEND_URL}/{CARD_FILE}?v={VERSION}"
    try:
        from homeassistant.components.lovelace.const import LOVELACE_DATA  # noqa: PLC0415

        data = hass.data.get(LOVELACE_DATA)
        if data is None or getattr(data, "resource_mode", "storage") != "storage":
            return False
        res = data.resources
        if not res.loaded:
            await res.async_load()
            res.loaded = True
        mine = [r for r in res.async_items() if str(r.get("url", "")).startswith(f"{FRONTEND_URL}/{CARD_FILE}")]
        if not mine:
            await res.async_create_item({"res_type": "module", "url": url})
        elif mine[0].get("url") != url:
            await res.async_update_item(mine[0]["id"], {"res_type": "module", "url": url})
        for extra in mine[1:]:
            await res.async_delete_item(extra["id"])
        return True
    except Exception:  # noqa: BLE001
        _LOGGER.warning("House Alarms: could not register the dashboard card resource", exc_info=True)
        return False


def _manager(hass: HomeAssistant) -> AlarmManager:
    mgr = hass.data.get(DOMAIN)
    if mgr is None:
        raise ServiceValidationError("House Alarms is not set up")
    return mgr


def _check_id(mgr: AlarmManager, alarm_id: str) -> None:
    if alarm_id not in mgr.alarms:
        raise ServiceValidationError(f"No alarm with id {alarm_id}")


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Register the card and services."""
    if getattr(hass, "http", None) is not None and "frontend" in hass.config.components:
        await hass.http.async_register_static_paths(
            [StaticPathConfig(FRONTEND_URL, str(Path(__file__).parent / "frontend"), False)]
        )
        if not await _async_register_resource(hass):
            # YAML-mode dashboards (or no lovelace): load the card on every page instead
            add_extra_js_url(hass, f"{FRONTEND_URL}/{CARD_FILE}?v={VERSION}")

    async def add(call: ServiceCall) -> ServiceResponse:
        mgr = _manager(hass)
        data = dict(call.data)
        owner = data.pop("owner")
        valid = {HOUSE, *(p.get("key") for p in mgr.people)}
        if owner not in valid:
            raise ServiceValidationError(f"Unknown owner {owner}; expected one of {sorted(valid)}")
        return {"alarm_id": mgr.add(owner, **data)}

    async def update(call: ServiceCall) -> None:
        mgr = _manager(hass)
        data = dict(call.data)
        alarm_id = data.pop("alarm_id")
        _check_id(mgr, alarm_id)
        mgr.update(alarm_id, **data)

    async def delete(call: ServiceCall) -> None:
        mgr = _manager(hass)
        _check_id(mgr, call.data["alarm_id"])
        mgr.delete(call.data["alarm_id"])

    async def ring(call: ServiceCall) -> ServiceResponse:
        mgr = _manager(hass)
        _check_id(mgr, call.data["alarm_id"])
        return {"result": await mgr.async_ring(call.data["alarm_id"], force=call.data["force"])}

    async def vacation(call: ServiceCall) -> None:
        _manager(hass).set_vacation(call.data["on"])

    hass.services.async_register(DOMAIN, "add", add, ADD_SCHEMA, supports_response=SupportsResponse.OPTIONAL)
    hass.services.async_register(DOMAIN, "update", update, UPDATE_SCHEMA)
    hass.services.async_register(DOMAIN, "delete", delete, ID_SCHEMA)
    hass.services.async_register(DOMAIN, "ring", ring, RING_SCHEMA, supports_response=SupportsResponse.OPTIONAL)
    hass.services.async_register(DOMAIN, "set_vacation", vacation, VACATION_SCHEMA)
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    mgr = AlarmManager(hass, dict(entry.options))
    await mgr.async_load()
    hass.data[DOMAIN] = mgr
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    mgr.start()
    entry.async_on_unload(entry.add_update_listener(_reload))
    return True


async def _reload(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    mgr: AlarmManager | None = hass.data.get(DOMAIN)
    if mgr:
        mgr.stop()
        await mgr.async_flush()
    ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if ok:
        hass.data.pop(DOMAIN, None)
    return ok
