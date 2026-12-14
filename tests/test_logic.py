from datetime import datetime
from zoneinfo import ZoneInfo

from custom_components.house_alarms.logic import DayContext, is_due, next_ring, skip_reason

TZ = ZoneInfo("America/New_York")


def ctx(**kw):
    base = dict(days_off_events=[], school_events=[], workday=True, vacation=False)
    base.update(kw)
    return DayContext(**base)


def alarm(**kw):
    a = {"owner": "amelia", "days_off": "school", "time": "07:00", "days": [0, 1, 2, 3, 4], "enabled": True}
    a.update(kw)
    return a


def test_rings_on_normal_school_day():
    assert skip_reason(alarm(), ctx(), "Amelia", True) is None


def test_vacation_wins_even_for_never():
    assert "vacation" in skip_reason(alarm(days_off="never"), ctx(vacation=True), "Amelia", True).lower()


def test_never_ignores_calendars():
    assert skip_reason(alarm(days_off="never"), ctx(workday=False, days_off_events=["Vacation"]), "Amelia", True) is None


def test_school_calendar_no_school():
    r = skip_reason(alarm(), ctx(school_events=["Holiday Recess: No School"]), "Amelia", True)
    assert r == "School: Holiday Recess: No School"


def test_school_events_ignored_for_work_rule():
    assert skip_reason(alarm(owner="scott", days_off="work"), ctx(school_events=["No School"]), "Scott", False) is None


def test_person_name_match_is_whole_word():
    assert skip_reason(alarm(), ctx(days_off_events=["Amelia off"]), "Amelia", True) == "Days Off: Amelia off"
    # 'Mel' must not match 'Melody off'
    assert skip_reason(alarm(owner="mel"), ctx(days_off_events=["Melody off"]), "Mel", True) is None


def test_kids_off_only_for_kids():
    assert skip_reason(alarm(), ctx(days_off_events=["Kids off"]), "Amelia", True) == "Days Off: Kids off"
    assert skip_reason(alarm(owner="scott", days_off="work"), ctx(days_off_events=["Kids off"]), "Scott", False) is None


def test_house_alarm_not_matched_by_names():
    assert skip_reason(alarm(owner="house"), ctx(days_off_events=["Scott off"]), "Whole home", False) is None


def test_weekend_holiday():
    assert skip_reason(alarm(owner="scott", days_off="work"), ctx(workday=False), "Scott", False) == "Weekend/holiday"


def test_unknown_workday_does_not_skip():
    assert skip_reason(alarm(), ctx(workday=None), "Amelia", True) is None


def test_next_ring_and_due():
    now = datetime(2026, 12, 11, 6, 59, 30, tzinfo=TZ)  # Friday
    a = alarm()
    assert next_ring(a, now) == datetime(2026, 12, 11, 7, 0, tzinfo=TZ)
    later = datetime(2026, 12, 11, 7, 0, 30, tzinfo=TZ)
    assert next_ring(a, later) == datetime(2026, 12, 14, 7, 0, tzinfo=TZ)  # Monday
    assert is_due(a, later)
    assert not is_due(alarm(enabled=False), later)
    assert next_ring(alarm(enabled=False), now) is None


def test_dimmable_and_ramp_plan():
    from custom_components.house_alarms.logic import is_dimmable, ramp_plan

    assert is_dimmable(["brightness"]) and is_dimmable(["color_temp", "xy"])
    assert not is_dimmable(["onoff"]) and not is_dimmable(None)
    assert ramp_plan(80, 0, 80) == [(0, 80)]
    assert ramp_plan(80, 0, 0) == [(0, 0), (2, 80)]  # blink: off, then target
    plan = ramp_plan(100, 10)
    assert plan[0] == (0, 0) and plan[-1] == (600, 100)
    assert all(a[0] < b[0] and a[1] <= b[1] for a, b in zip(plan, plan[1:]))
    one = ramp_plan(100, 1)  # short fades use ~2 s steps
    assert one[1][0] <= 2.5 and len(one) > 20
    down = ramp_plan(20, 5, 100)  # fading down works too
    assert down[0] == (0, 100) and down[-1][1] == 20


def test_aliases_match():
    a = alarm(owner="mom_and_dad", days_off="work")
    assert skip_reason(a, ctx(days_off_events=["Parents off"]), ["Mom and Dad", "Parents"], False) == "Days Off: Parents off"
    assert skip_reason(a, ctx(days_off_events=["Mom and Dad off"]), ["Mom and Dad", "Parents"], False)
    assert skip_reason(a, ctx(days_off_events=["Dad golf"]), ["Mom and Dad", "Parents"], False) is None


def test_music_command_always_apple_music():
    from custom_components.house_alarms.logic import music_command
    assert music_command("Christmas music") == "play Christmas music on Apple Music"
    assert music_command("play morning jazz") == "play morning jazz on Apple Music"
    assert music_command("Alexa, play Taylor Swift on Spotify") == "play Taylor Swift on Apple Music"
    assert music_command("I'm walking on sunshine.") == "play I'm walking on sunshine. on Apple Music"
    assert music_command("jazz on Amazon Music") == "play jazz on Apple Music"
    assert music_command("jazz on apple music") == "play jazz on Apple Music"
    assert music_command("   ") == ""
