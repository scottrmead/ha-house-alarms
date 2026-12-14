# House Alarms

Whole-home and per-person alarms for Home Assistant, with **automatic days off**:
alarms skip themselves on school holidays, weekends/public holidays, vacations,
or a person's day off — driven by calendars you already have.

- Unlimited alarms, stored in Home Assistant's own storage (no helpers to pre-create).
- Each alarm gets a device with **Enabled** and **Skip next** switches and a **Next ring** sensor, so it works in automations and voice.
- A dashboard card (`custom:house-alarms-card`) with collapsible rows: name, time, days, Enabled, Skip next; open a row for details, Test, Delete.
- Lights per alarm, each with its own start (before / at / after the alarm), target brightness and fade-in time. Lights-only alarms (no sound) are supported.
- Plays a spoken announcement on the speakers of a room: any `media_player` that supports `tts.speak` (local TTS engines like Piper work), and **Amazon Echo devices** via [Alexa Media Player](https://github.com/alandtse/alexa_media_player) (Alexa speaks the text itself).

## Install (HACS)

1. HACS → ⋮ → Custom repositories → `scottrmead/ha-house-alarms`, category **Integration**.
2. Install **House Alarms**, restart Home Assistant.
3. Settings → Devices & services → Add integration → **House Alarms**.

The card is registered automatically as a dashboard resource (or loaded globally for YAML-mode dashboards).

## Options

| Option | Example |
|---|---|
| People | `[{"name": "Mom and Dad", "aliases": ["Parents"]}, {"name": "Amelia", "kid": true}]` |
| Rooms | `{"Kitchen": ["media_player.kitchen"], "Whole house": ["media_player.kitchen", "media_player.office"]}` |
| Text-to-speech engine | `tts.piper` |
| Days Off calendar | `calendar.days_off` (a Local Calendar) |
| School calendar | `calendar.school_district` (Remote Calendar / iCal) |
| Workday sensor | `binary_sensor.workday_sensor` |
| Repeat / delay | announce 2×, 8 s apart |
| Override Echo Do Not Disturb | on: DND is paused while the alarm speaks, then restored |

## Music

After the announcement, an alarm can ask the room's Echo speakers to play something — written the
way you'd say it to Alexa (`morning acoustic playlist`, `Christmas music`, `Taylor Swift`). Music always
comes from **Apple Music**: `on Apple Music` is added automatically and any other service named is replaced.
(Amazon Music on an individual plan only streams to one Echo at a time, so two alarms ringing together
collided; Apple Music plays on several Echos at once.) It can stop by itself after N minutes. Requires an Echo (Alexa Media Player) in the room; Test plays 30 seconds.

## Days-off rules

People can have `aliases` (e.g. `Parents`) that also match Days Off events.

Each alarm has an **On days off** rule:

- **Skip school days off** (`school`) – skips when the school calendar or Days Off calendar says *No School / recess / snow day*, and on weekends/holidays.
- **Skip holidays & weekends** (`work`) – skips when the workday sensor is off.
- **Never skip** (`never`) – ignores calendars (still honours vacation mode).

Always, regardless of rule (except *never*), an alarm skips when the Days Off calendar has an event today containing:
`Vacation` / `Everyone off` (everyone), the person's name (`Amelia off`, `Scott sick`), or `Kids off` (people marked `kid`).

**House vacation** (switch) silences every alarm. **Skip next** is used up only on a day the alarm would otherwise ring.

## Lights

Each alarm can control any number of lights, each with its own timing:

- **Start** – minutes before the alarm (e.g. 20 min before), at alarm time, or after it (e.g. 10 min after).
- **From** – the level the light jumps to at its start time (default **Off**), *even if it is already on*.
- **To** – target level.
- **Fade** – how long to go from *From* to *To* (0 = a quick blink to the target).

That makes attention-getters possible: kitchen lights that are normally on go dark when the bus
alarm starts, then fade back up. On/off lights can blink (off, then back on right away or after N minutes). If someone switches a light off during a fade, it's
left off. Day-off rules are decided once per alarm occurrence — at the earliest light start — so lights
don't come on for a skipped alarm, and *Skip next* is used exactly once.

Service format: `lights: [{"entity_id": "light.kitchen", "offset": 0, "start_brightness": 0, "brightness": 100, "duration": 1}]`.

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

`house_alarms.add` (returns `alarm_id`), `house_alarms.update`, `house_alarms.delete`,
`house_alarms.ring` (`force: true` to test), `house_alarms.set_vacation`.

Events: `house_alarms_rang`, `house_alarms_skipped`, `house_alarms_failed`.

## Development

```sh
uv venv --python 3.13 .venv && uv pip install --python .venv/bin/python pytest-homeassistant-custom-component
.venv/bin/python -m pytest
```
