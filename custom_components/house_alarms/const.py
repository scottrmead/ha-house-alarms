"""Constants for House Alarms."""

from __future__ import annotations

DOMAIN = "house_alarms"
VERSION = "0.8.3"

STORAGE_KEY = f"{DOMAIN}.alarms"
STORAGE_VERSION = 1

FRONTEND_URL = f"/{DOMAIN}_static"
CARD_FILE = "house-alarms-card.js"

HOUSE = "house"

# Config entry option keys
CONF_PEOPLE = "people"  # list of {"key", "name", "kid"}
CONF_ROOMS = "rooms"  # {"Room name": ["media_player.x", ...]}
CONF_TTS_ENGINE = "tts_engine"
CONF_DAYS_OFF_CALENDAR = "days_off_calendar"
CONF_SCHOOL_CALENDAR = "school_calendar"
CONF_WORKDAY_SENSOR = "workday_sensor"
CONF_REPEAT = "repeat"
CONF_REPEAT_DELAY = "repeat_delay"
CONF_OVERRIDE_DND = "override_dnd"

DEFAULT_OPTIONS = {
    CONF_PEOPLE: [],
    CONF_ROOMS: {},
    CONF_TTS_ENGINE: "",
    CONF_DAYS_OFF_CALENDAR: "",
    CONF_SCHOOL_CALENDAR: "",
    CONF_WORKDAY_SENSOR: "",
    CONF_REPEAT: 2,
    CONF_REPEAT_DELAY: 8,
    CONF_OVERRIDE_DND: True,
}

# Days-off rules
RULE_SCHOOL = "school"  # skip on No School days, weekends and holidays
RULE_WORK = "work"  # skip on weekends and holidays
RULE_NEVER = "never"  # ignore calendars
RULES = [RULE_SCHOOL, RULE_WORK, RULE_NEVER]

# Calendar keywords
HOUSE_OFF_RE = r"vacation|everyone off|house off"
KIDS_OFF_RE = r"kids off|kids sleep in"
DAYS_OFF_SCHOOL_RE = r"no school|school closed|snow day|school off|school break|recess"
SCHOOL_CAL_RE = r"no school|schools closed|school closed|closed for"

ALARM_FIELDS = (
    "label",
    "time",
    "days",
    "days_off",
    "room",
    "volume",
    "announcement",
    "enabled",
    "skip_next",
    "lights",
    "music",
    "music_minutes",
    "music_volume",
)

# Each light: {"entity_id", "offset" (min, -=before alarm, +=after), "brightness" (%), "duration" (min to reach it)}
MAX_LIGHT_MINUTES = 180

SIGNAL_ALARM_ADDED = f"{DOMAIN}_alarm_added"
SIGNAL_ALARM_UPDATED = f"{DOMAIN}_alarm_updated_{{}}"
SIGNAL_ALARM_REMOVED = f"{DOMAIN}_alarm_removed_{{}}"
SIGNAL_STATE_UPDATED = f"{DOMAIN}_state_updated"

EVENT_RANG = f"{DOMAIN}_rang"
EVENT_SKIPPED = f"{DOMAIN}_skipped"
EVENT_FAILED = f"{DOMAIN}_failed"
