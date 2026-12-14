import asyncio
from datetime import timedelta
from unittest.mock import patch

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_fire_time_changed, async_mock_service

from homeassistant.core import HomeAssistant, ServiceResponse, SupportsResponse
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util

from custom_components.house_alarms.const import DOMAIN

OPTIONS = {
    "people": [{"key": "scott", "name": "Scott", "kid": False}, {"key": "amelia", "name": "Amelia", "kid": True}],
    "rooms": {"Kitchen": ["media_player.kitchen"], "Gone": ["media_player.gone"]},
    "tts_engine": "tts.test",
    "days_off_calendar": "calendar.days_off",
    "school_calendar": "",
    "workday_sensor": "binary_sensor.workday",
    "repeat": 1,
    "repeat_delay": 0,
}


@pytest.fixture
async def setup(hass: HomeAssistant):
    await async_setup_component(hass, "persistent_notification", {})
    hass.states.async_set("media_player.kitchen", "idle")
    hass.states.async_set("binary_sensor.workday", "on")
    hass.states.async_set("calendar.days_off", "off")
    events = {"list": []}

    async def get_events(call) -> ServiceResponse:
        return {"calendar.days_off": {"events": [{"summary": s} for s in events["list"]]}}

    hass.services.async_register("calendar", "get_events", get_events, supports_response=SupportsResponse.ONLY)
    tts = async_mock_service(hass, "tts", "speak")
    vol = async_mock_service(hass, "media_player", "volume_set")
    entry = MockConfigEntry(domain=DOMAIN, data={}, options=OPTIONS)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return {"entry": entry, "tts": tts, "vol": vol, "events": events}


async def _add(hass, **data):
    res = await hass.services.async_call(DOMAIN, "add", data, blocking=True, return_response=True)
    await hass.async_block_till_done()
    return res["alarm_id"]


def _sensor(hass, alarm_id):
    for st in hass.states.async_all("sensor"):
        if st.attributes.get("house_alarms_id") == alarm_id:
            return st
    return None


async def test_add_update_delete(hass: HomeAssistant, setup):
    aid = await _add(hass, owner="amelia", label="School", time="06:45", days=[0, 1, 2, 3, 4], room="Kitchen")
    st = _sensor(hass, aid)
    assert st is not None
    assert st.attributes["label"] == "School" and st.attributes["owner_name"] == "Amelia"
    assert st.attributes["days_off"] == "school"  # kid default
    assert st.attributes["enabled"] is False
    reg = er.async_get(hass)
    switches = [e for e in reg.entities.values() if e.unique_id.startswith(aid)]
    assert len(switches) == 3  # sensor + enabled + skip_next

    await hass.services.async_call(DOMAIN, "update", {"alarm_id": aid, "enabled": True, "label": "Wake up"}, blocking=True)
    await hass.async_block_till_done()
    st = _sensor(hass, aid)
    assert st.attributes["enabled"] is True and st.attributes["label"] == "Wake up"
    assert st.state not in ("unknown", "unavailable")  # next ring timestamp

    summary = [s for s in hass.states.async_all("sensor") if s.attributes.get("house_alarms_summary")][0]
    assert summary.state == "1"
    assert [o["key"] for o in summary.attributes["owners"]] == ["house", "scott", "amelia"]

    await hass.services.async_call(DOMAIN, "delete", {"alarm_id": aid}, blocking=True)
    await hass.async_block_till_done()
    assert _sensor(hass, aid) is None
    assert not [e for e in reg.entities.values() if e.unique_id.startswith(aid)]


async def test_unknown_owner_rejected(hass: HomeAssistant, setup):
    with pytest.raises(Exception):
        await hass.services.async_call(DOMAIN, "add", {"owner": "nobody"}, blocking=True, return_response=True)


async def test_ring_and_skip_rules(hass: HomeAssistant, setup):
    aid = await _add(hass, owner="amelia", room="Kitchen", announcement="Hi", enabled=True)
    ring = lambda force=False: hass.services.async_call(  # noqa: E731
        DOMAIN, "ring", {"alarm_id": aid, "force": force}, blocking=True, return_response=True
    )
    res = await ring()
    assert "rang in Kitchen" in res["result"]
    assert setup["tts"][-1].data["media_player_entity_id"] == ["media_player.kitchen"]
    assert setup["vol"][-1].data["volume_level"] == 0.6

    setup["events"]["list"] = ["Amelia off"]
    res = await ring()
    assert "skipped: Days Off: Amelia off" in res["result"]
    res = await ring(force=True)
    assert "rang" in res["result"]
    setup["events"]["list"] = []

    # skip next is consumed only on a day it would ring
    await hass.services.async_call(DOMAIN, "update", {"alarm_id": aid, "skip_next": True}, blocking=True)
    hass.states.async_set("binary_sensor.workday", "off")
    res = await ring()
    assert "Weekend/holiday" in res["result"]
    assert _sensor(hass, aid).attributes["skip_next"] is True
    hass.states.async_set("binary_sensor.workday", "on")
    res = await ring()
    assert "Skip next was on" in res["result"]
    await hass.async_block_till_done()
    assert _sensor(hass, aid).attributes["skip_next"] is False

    # vacation switch
    await hass.services.async_call(DOMAIN, "set_vacation", {"on": True}, blocking=True)
    res = await ring()
    assert "vacation" in res["result"]
    await hass.services.async_call(DOMAIN, "set_vacation", {"on": False}, blocking=True)


async def test_no_speaker_notifies(hass: HomeAssistant, setup):
    aid = await _add(hass, owner="scott", room="Gone", enabled=True)
    res = await hass.services.async_call(DOMAIN, "ring", {"alarm_id": aid, "force": True}, blocking=True, return_response=True)
    assert "FAILED" in res["result"]


async def test_scheduled_tick_rings(hass: HomeAssistant, setup):
    now = dt_util.now()
    target = (now + timedelta(minutes=2)).replace(second=0, microsecond=0)
    aid = await _add(hass, owner="house", room="Kitchen", enabled=True, days=list(range(7)), time=target.strftime("%H:%M"), days_off="never")
    before = len(setup["tts"])
    async_fire_time_changed(hass, target)
    await hass.async_block_till_done()
    assert len(setup["tts"]) == before + 1
    assert "rang" in _sensor(hass, aid).attributes["last_result"]


async def test_persistence(hass: HomeAssistant, setup):
    aid = await _add(hass, owner="scott", label="Gym")
    entry = setup["entry"]
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert _sensor(hass, aid).attributes["label"] == "Gym"


async def test_config_flow(hass: HomeAssistant):
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    assert result["type"] == "form"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {"people": ["Margaret", {"name": "Scott"}], "rooms": {"Kitchen": ["media_player.k"]}}
    )
    assert result["type"] == "create_entry"
    assert result["options"]["people"][0] == {"key": "margaret", "name": "Margaret", "kid": False}


@pytest.fixture
def lights(hass):
    """Records turn_on (brightness_pct) and turn_off (as pct 0) in one list."""
    hass.states.async_set("light.dim", "off", {"supported_color_modes": ["brightness"]})
    hass.states.async_set("light.plain", "off", {"supported_color_modes": ["onoff"]})
    calls = async_mock_service(hass, "light", "turn_on")
    offs = async_mock_service(hass, "light", "turn_off")

    class Both(list):
        def clear(self):
            calls.clear(); offs.clear()

        def __iter__(self):
            return iter(sorted(calls + offs, key=lambda c: c.time_fired if hasattr(c, "time_fired") else 0))

        def __len__(self):
            return len(calls) + len(offs)

        def __bool__(self):
            return bool(calls or offs)

    b = Both()
    b.on, b.off = calls, offs
    return b


async def test_test_button_lights_to_target(hass: HomeAssistant, setup, lights):
    aid = await _add(hass, owner="scott", room="Kitchen", enabled=True,
                     lights=[{"entity_id": "light.dim", "brightness": 70, "offset": -10, "duration": 10}, "light.plain"])
    real_sleep = asyncio.sleep

    async def no_wait(_s):
        await real_sleep(0)

    with patch("custom_components.house_alarms.manager.asyncio.sleep", no_wait):
        res = await hass.services.async_call(DOMAIN, "ring", {"alarm_id": aid, "force": True}, blocking=True, return_response=True)
        await hass.async_block_till_done()
    assert "+ 2 lights" in res["result"]
    calls = {tuple(c.data["entity_id"]): c.data for c in lights.on}
    assert calls[("light.dim",)]["brightness_pct"] == 70
    assert "brightness_pct" not in calls[("light.plain",)]
    st = _sensor(hass, aid)
    assert st.attributes["lights"][1] == {"entity_id": "light.plain", "offset": 0, "brightness": 100, "duration": 0, "start_brightness": 0}


async def test_lights_only_no_sound(hass: HomeAssistant, setup, lights):
    aid = await _add(hass, owner="scott", room="", lights=["light.plain"], enabled=True)
    before = len(setup["tts"])
    res = await hass.services.async_call(DOMAIN, "ring", {"alarm_id": aid, "force": True}, blocking=True, return_response=True)
    assert "lights (1)" in res["result"] and len(setup["tts"]) == before


async def _fire(hass, when, freezer=None):
    if freezer is not None:
        # jump the clock to just before `when` so the minute listener reschedules from there
        prev = when - timedelta(seconds=59)
        freezer.move_to(prev)
        async_fire_time_changed(hass, prev)
        await hass.async_block_till_done()
        freezer.move_to(when)

    async def fast_sleep(_s):
        hass.states.async_set("light.dim", "on", {"supported_color_modes": ["brightness"]})

    with patch("custom_components.house_alarms.manager.asyncio.sleep", fast_sleep):
        async_fire_time_changed(hass, when)
        await hass.async_block_till_done()


async def test_light_offsets_before_at_after(hass: HomeAssistant, setup, lights):
    now = dt_util.now().replace(second=0, microsecond=0)
    alarm_at = now + timedelta(minutes=40)
    await _add(
        hass, owner="scott", room="Kitchen", enabled=True, days=list(range(7)), days_off="never",
        time=alarm_at.strftime("%H:%M"),
        lights=[
            {"entity_id": "light.dim", "offset": -20, "brightness": 80, "duration": 20},
            {"entity_id": "light.plain", "offset": 10},
        ],
    )
    # 20 minutes before: the dimmer ramps 1% -> 80%
    await _fire(hass, alarm_at - timedelta(minutes=20))
    assert [c.data["entity_id"] for c in lights.off] == [["light.dim"]]  # starts from off
    dim = [c.data["brightness_pct"] for c in lights.on if c.data["entity_id"] == ["light.dim"]]
    assert dim[0] <= 5 and dim[-1] == 80 and len(dim) > 10
    assert not [c for c in lights.on if c.data["entity_id"] == ["light.plain"]]
    # at alarm time nothing new for the lights
    lights.clear()
    await _fire(hass, alarm_at)
    assert not lights
    # 10 minutes after: the on/off light blinks off then on
    await _fire(hass, alarm_at + timedelta(minutes=10))
    assert [c.data for c in lights.off] == [{"entity_id": ["light.plain"]}]
    assert [c.data for c in lights.on] == [{"entity_id": ["light.plain"]}]


async def test_light_skipped_on_day_off_and_skip_next_used_once(hass: HomeAssistant, setup, lights, freezer):
    now = dt_util.now().replace(second=0, microsecond=0)
    alarm_at = now + timedelta(minutes=30)
    aid = await _add(
        hass, owner="scott", room="Kitchen", enabled=True, days=list(range(7)), days_off="work",
        time=alarm_at.strftime("%H:%M"), skip_next=True,
        lights=[{"entity_id": "light.dim", "offset": -15, "brightness": 50, "duration": 5}],
    )
    before = len(setup["tts"])
    await _fire(hass, alarm_at - timedelta(minutes=15), freezer)  # decision made here: skip next
    await _fire(hass, alarm_at, freezer)  # same occurrence: still skipped, flag not consumed twice
    assert not lights and len(setup["tts"]) == before
    st = _sensor(hass, aid)
    assert "Skip next was on" in st.attributes["last_result"] and st.attributes["skip_next"] is False
    # next day it rings normally
    await _fire(hass, alarm_at + timedelta(days=1) - timedelta(minutes=15), freezer)
    assert lights


async def test_bus_style_light_already_on_goes_dark_then_ramps(hass: HomeAssistant, setup, lights):
    hass.states.async_set("light.kitchen", "on", {"supported_color_modes": ["brightness"], "brightness": 255})
    now = dt_util.now().replace(second=0, microsecond=0)
    alarm_at = now + timedelta(minutes=5)
    await _add(
        hass, owner="house", room="Kitchen", enabled=True, days=list(range(7)), days_off="never",
        time=alarm_at.strftime("%H:%M"),
        lights=[{"entity_id": "light.kitchen", "offset": 0, "start_brightness": 0, "brightness": 100, "duration": 1}],
    )

    async def sleep_keep_on(_s):
        hass.states.async_set("light.kitchen", "on", {"supported_color_modes": ["brightness"]})

    with patch("custom_components.house_alarms.manager.asyncio.sleep", sleep_keep_on):
        async_fire_time_changed(hass, alarm_at)
        await hass.async_block_till_done()
    assert [c.data["entity_id"] for c in lights.off] == [["light.kitchen"]]
    pcts = [c.data["brightness_pct"] for c in lights.on if c.data["entity_id"] == ["light.kitchen"]]
    assert pcts[0] <= 5 and pcts[-1] == 100 and len(pcts) >= 20  # ~2 s steps over 1 minute


async def test_alexa_targets_use_notify(hass: HomeAssistant, setup):
    reg = er.async_get(hass)
    reg.async_get_or_create("media_player", "alexa_media", "echo-1", suggested_object_id="echo_kitchen")
    hass.states.async_set("media_player.echo_kitchen", "idle")
    notify = async_mock_service(hass, "notify", "alexa_media")
    mgr = hass.data[DOMAIN]
    mgr.options["rooms"] = {"Kitchen": ["media_player.kitchen", "media_player.echo_kitchen"]}
    mgr.options["repeat"] = 2
    aid = await _add(hass, owner="house", room="Kitchen", announcement="Bus time", enabled=True)
    before = len(setup["tts"])
    real_sleep = asyncio.sleep

    async def no_wait(_s):
        await real_sleep(0)

    with patch("custom_components.house_alarms.manager.asyncio.sleep", no_wait):
        res = await hass.services.async_call(DOMAIN, "ring", {"alarm_id": aid, "force": True}, blocking=True, return_response=True)
    assert "rang in Kitchen" in res["result"]
    assert len(notify) == 1  # all repeats in one Alexa message
    assert notify[-1].data == {"message": "Bus time ... Bus time", "target": ["media_player.echo_kitchen"], "data": {"type": "tts"}}
    assert setup["tts"][-1].data["media_player_entity_id"] == ["media_player.kitchen"]
    assert len(setup["tts"]) == before + 2  # other speakers still get each repeat


async def test_alexa_dnd_paused_and_restored(hass: HomeAssistant, setup):
    from homeassistant.helpers import device_registry as dr

    entry = setup["entry"]
    dev = dr.async_get(hass).async_get_or_create(config_entry_id=entry.entry_id, identifiers={("alexa_media", "echo-2")})
    reg = er.async_get(hass)
    reg.async_get_or_create("media_player", "alexa_media", "echo-2", suggested_object_id="echo_bed", device_id=dev.id)
    reg.async_get_or_create("switch", "alexa_media", "echo-2-dnd", suggested_object_id="echo_bed_do_not_disturb", device_id=dev.id)
    hass.states.async_set("media_player.echo_bed", "idle")
    hass.states.async_set("switch.echo_bed_do_not_disturb", "on")
    async_mock_service(hass, "notify", "alexa_media")
    offs = async_mock_service(hass, "switch", "turn_off")
    ons = async_mock_service(hass, "switch", "turn_on")
    hass.data[DOMAIN].options["rooms"] = {"Bed": ["media_player.echo_bed"]}
    aid = await _add(hass, owner="amelia", room="Bed", enabled=True)
    real_sleep = asyncio.sleep

    async def no_wait(_s):
        await real_sleep(0)

    with patch("custom_components.house_alarms.manager.asyncio.sleep", no_wait):
        res = await hass.services.async_call(DOMAIN, "ring", {"alarm_id": aid, "force": True}, blocking=True, return_response=True)
    assert "rang" in res["result"]
    assert offs[0].data["entity_id"] == ["switch.echo_bed_do_not_disturb"]
    assert ons[-1].data["entity_id"] == ["switch.echo_bed_do_not_disturb"]


async def test_music_after_announcement_on_echos(hass: HomeAssistant, setup):
    reg = er.async_get(hass)
    reg.async_get_or_create("media_player", "alexa_media", "echo-3", suggested_object_id="echo_room")
    hass.states.async_set("media_player.echo_room", "idle")
    async_mock_service(hass, "notify", "alexa_media")
    plays = async_mock_service(hass, "media_player", "play_media")
    pauses = async_mock_service(hass, "media_player", "media_pause")
    hass.data[DOMAIN].options["rooms"] = {"Room": ["media_player.echo_room", "media_player.kitchen"]}
    vols = async_mock_service(hass, "media_player", "volume_set")
    aid = await _add(hass, owner="amelia", room="Room", enabled=True, volume=80, music="morning jazz", music_minutes=10, music_volume=25)
    order = []
    real_sleep = asyncio.sleep

    async def rec_sleep(s):
        order.append(("sleep", s))
        await real_sleep(0)

    with patch("custom_components.house_alarms.manager.asyncio.sleep", rec_sleep):
        res = await hass.services.async_call(DOMAIN, "ring", {"alarm_id": aid, "force": True}, blocking=True, return_response=True)
    assert ("sleep", 2.5) in order  # play is requested 2.5 s ahead of the music volume
    # short announcement: the music request must still wait for the TTS to reach Amazon first
    assert order[[s for _, s in order].index(2.5) - 1] == ("sleep", 4.0)
    levels = [c.data["volume_level"] for c in vols]
    assert levels[0] == 0.8 and levels[1] == 0.25
    assert "+ music" in res["result"]
    assert plays[-1].data == {"entity_id": "media_player.echo_room", "media_content_type": "custom", "media_content_id": "play morning jazz on Apple Music"}
    levels = [c.data["volume_level"] for c in vols]
    assert levels[0] == 0.8 and levels[-1] == 0.25  # voice first, then music
    async_fire_time_changed(hass, dt_util.utcnow() + timedelta(seconds=31))  # test mode stops after 30 s
    await hass.async_block_till_done()
    assert pauses and pauses[-1].data["entity_id"] == ["media_player.echo_room"]


async def test_music_needs_echo(hass: HomeAssistant, setup):
    aid = await _add(hass, owner="amelia", room="Kitchen", enabled=True, music="play jazz")
    res = await hass.services.async_call(DOMAIN, "ring", {"alarm_id": aid, "force": True}, blocking=True, return_response=True)
    assert "music skipped" in res["result"]
