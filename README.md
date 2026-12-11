# House Alarms

Whole-home and per-person alarms for Home Assistant, with **automatic days off**:
alarms skip themselves on school holidays, weekends/public holidays, vacations,
or a person's day off — driven by calendars you already have.

- Unlimited alarms, stored in Home Assistant's own storage (no helpers to pre-create).
- Each alarm gets a device with **Enabled** and **Skip next** switches and a **Next ring** sensor, so it works in automations and voice.
- A dashboard card (`custom:house-alarms-card`) with collapsible rows: name, time, days, Enabled, Skip next; open a row for details, Test, Delete.
- Turns on lights at alarm time; **dimmers can ramp up** gradually (e.g. starting 20 minutes early) to reach the target brightness when the alarm goes off. Lights-only alarms (no sound) are supported.
- Plays a spoken announcement on the speakers of a room (any `media_player` that supports `tts.speak`) — local TTS engines like Piper work.

## Install (HACS)

1. HACS → ⋮ → Custom repositories → `scottrmead/ha-house-alarms`, category **Integration**.
2. Install **House Alarms**, restart Home Assistant.
3. Settings → Devices & services → Add integration → **House Alarms**.

The card is registered automatically — no Lovelace resource needed.

## Options

| Option | Example |
|---|---|
| People | `[{"name": "Scott"}, {"name": "Amelia", "kid": true}]` |
| Rooms | `{"Kitchen": ["media_player.kitchen"], "Whole house": ["media_player.kitchen", "media_player.office"]}` |
| Text-to-speech engine | `tts.piper` |
| Days Off calendar | `calendar.days_off` (a Local Calendar) |
| School calendar | `calendar.school_district` (Remote Calendar / iCal) |
| Workday sensor | `binary_sensor.workday_sensor` |
| Repeat / delay | announce 2×, 8 s apart |

## Days-off rules

Each alarm has an **On days off** rule:

- **Skip school days off** (`school`) – skips when the school calendar or Days Off calendar says *No School / recess / snow day*, and on weekends/holidays.
- **Skip holidays & weekends** (`work`) – skips when the workday sensor is off.
- **Never skip** (`never`) – ignores calendars (still honours vacation mode).

Always, regardless of rule (except *never*), an alarm skips when the Days Off calendar has an event today containing:
`Vacation` / `Everyone off` (everyone), the person's name (`Amelia off`, `Scott sick`), or `Kids off` (people marked `kid`).

**House vacation** (switch) silences every alarm. **Skip next** is used up only on a day the alarm would otherwise ring.

## Lights

Each alarm can turn on any number of lights. Dimmable lights use the alarm's **Brightness**;
with **Ramp up** set, they start that many minutes before the alarm at 1% and brighten in ~30-second
steps to reach the target at alarm time. On/off lights simply turn on at alarm time. If someone
turns a light off during the ramp, it's left off. Day-off rules are checked when the ramp starts,
so lights don't come on for a skipped alarm.

## Card

```yaml
type: custom:house-alarms-card
title: Whole-home alarms
owners: house          # or a person key, a list of keys, "people", or "all"
```

```yaml
type: custom:house-alarms-card
title: Individual alarms
owners: people
collapsible: true      # whole card collapses; each person is a collapsible group
```

## Services

`house_alarms.add` (returns `alarm_id`; fields include `lights`, `light_brightness`, `light_ramp`), `house_alarms.update`, `house_alarms.delete`,
`house_alarms.ring` (`force: true` to test), `house_alarms.set_vacation`.

Events: `house_alarms_rang`, `house_alarms_skipped`, `house_alarms_failed`.

## Development

```sh
uv venv --python 3.13 .venv && uv pip install --python .venv/bin/python pytest-homeassistant-custom-component
.venv/bin/python -m pytest
```
