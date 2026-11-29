"""Callback-time resolver tests: workbook rules F4-F11, boundary examples, and labeled-call cases."""
import pytest

from aster_vale.timeparse import days_later_at_11, format_ts, parse_call_time, read_day_and_time, resolve

day = tm = dict  # day/time parts as the LLM returns them; missing keys mean "none"


def r(call, d=None, t=None):
    dt = resolve(d, t, parse_call_time(call))
    return format_ts(dt) if dt else None


MON_1400 = "2026-11-09T14:00:00+05:30"  # Monday, as in EX1


# --- Workbook boundary examples ---
def test_ex1_tomorrow_at_4_is_pm():
    assert r(MON_1400, day(kind="tomorrow"), tm(kind="clock", hour=4)) == "2026-11-10T16:00:00+05:30"


def test_ex2_vague_fallback_plus_3():
    assert format_ts(days_later_at_11(parse_call_time(MON_1400), 3)) == "2026-11-12T11:00:00+05:30"


def test_ex4_default_plus_1():
    assert format_ts(days_later_at_11(parse_call_time(MON_1400), 1)) == "2026-11-10T11:00:00+05:30"


# --- F4 relative days ---
@pytest.mark.parametrize("d,expected", [
    (day(kind="tomorrow"), "2026-11-10T11:00:00+05:30"),
    (day(kind="day_after_tomorrow"), "2026-11-11T11:00:00+05:30"),
    (day(kind="in_n_days", n=5), "2026-11-14T11:00:00+05:30"),
    (day(kind="weekday", weekday="monday"), "2026-11-16T11:00:00+05:30"),  # bare weekday: strictly future
    (day(kind="weekday", weekday="wednesday"), "2026-11-11T11:00:00+05:30"),
    (day(kind="weekday", weekday="wednesday", qualifier="next"), "2026-11-18T11:00:00+05:30"),
    (day(kind="weekday", weekday="sunday", qualifier="next"), "2026-11-22T11:00:00+05:30"),
    (day(kind="weekday", weekday="friday", qualifier="this"), "2026-11-13T11:00:00+05:30"),
    (day(kind="next_week"), "2026-11-16T11:00:00+05:30"),
])
def test_relative_days(d, expected):
    assert r(MON_1400, d) == expected


def test_this_weekday_today_with_future_time():
    assert r(MON_1400, day(kind="weekday", weekday="monday", qualifier="this"),
             tm(kind="part_of_day", part="evening")) == "2026-11-09T18:00:00+05:30"


def test_this_weekday_today_with_past_time_moves_a_week():
    assert r(MON_1400, day(kind="weekday", weekday="monday", qualifier="this"),
             tm(kind="part_of_day", part="morning")) == "2026-11-16T10:00:00+05:30"


# --- F5 times ---
@pytest.mark.parametrize("t,expected", [
    (tm(kind="clock", hour=5), "2026-11-10T17:00:00+05:30"),  # 1-7 -> PM
    (tm(kind="clock", hour=7, minute=30), "2026-11-10T19:30:00+05:30"),
    (tm(kind="clock", hour=8), "2026-11-10T08:00:00+05:30"),  # 8-11 -> AM
    (tm(kind="clock", hour=12), "2026-11-10T12:00:00+05:30"),  # 12 -> noon
    (tm(kind="clock", hour=6, meridiem="am"), "2026-11-10T06:00:00+05:30"),  # explicit wins
    (tm(kind="clock", hour=9, meridiem="pm"), "2026-11-10T21:00:00+05:30"),
    (tm(kind="clock", hour=16, minute=30), "2026-11-10T16:30:00+05:30"),
    (tm(kind="part_of_day", part="morning"), "2026-11-10T10:00:00+05:30"),
    (tm(kind="part_of_day", part="afternoon"), "2026-11-10T15:00:00+05:30"),
    (tm(kind="part_of_day", part="evening"), "2026-11-10T18:00:00+05:30"),
    (tm(kind="part_of_day", part="lunch"), "2026-11-10T13:00:00+05:30"),
])
def test_times_tomorrow(t, expected):
    assert r(MON_1400, day(kind="tomorrow"), t) == expected


def test_time_only_future_today():
    assert r(MON_1400, None, tm(kind="clock", hour=5)) == "2026-11-09T17:00:00+05:30"


def test_time_only_past_means_tomorrow():
    assert r(MON_1400, None, tm(kind="clock", hour=11)) == "2026-11-10T11:00:00+05:30"


def test_explicit_today_past_time_is_rejected():
    assert r(MON_1400, day(kind="today"), tm(kind="clock", hour=11)) is None


# --- F6 absolute dates ---
def test_month_day_without_year_next_future():
    assert r(MON_1400, day(kind="explicit_date", day_of_month=5, month=1)) == "2027-01-05T11:00:00+05:30"


def test_bare_day_number_this_month():
    assert r(MON_1400, day(kind="explicit_date", day_of_month=26)) == "2026-11-26T11:00:00+05:30"


def test_bare_day_number_rolls_to_next_month():
    assert r(MON_1400, day(kind="explicit_date", day_of_month=3)) == "2026-12-03T11:00:00+05:30"


def test_explicit_past_full_date_is_rejected():
    assert r(MON_1400, day(kind="explicit_date", day_of_month=1, month=11, year=2026)) is None


# --- F10 intervals ---
def test_in_minutes_keeps_seconds():
    assert r("2026-10-15T14:11:01+05:30", None, tm(kind="in_minutes", n=15)) == "2026-10-15T14:26:01+05:30"


def test_in_hours():
    assert r(MON_1400, None, tm(kind="in_hours", n=2)) == "2026-11-09T16:00:00+05:30"


# --- F11 months ---
def test_in_one_month_clamps():
    assert r("2027-01-31T10:00:00+05:30", day(kind="in_one_month")) == "2027-02-28T11:00:00+05:30"


def test_next_month_is_first():
    assert r(MON_1400, day(kind="next_month")) == "2026-12-01T11:00:00+05:30"


# --- Labeled calls (gold next_call_at) ---
def test_avt026_wednesday_from_saturday():
    assert r("2026-10-17T12:49:44+05:30", day(kind="weekday", weekday="wednesday")) == "2026-10-21T11:00:00+05:30"


def test_avt029_4th_november_earliest_of_window():
    assert r("2026-10-17T18:05:01+05:30", day(kind="explicit_date", day_of_month=4, month=11)) \
        == "2026-11-04T11:00:00+05:30"


def test_avt044_this_evening():
    assert r("2026-10-15T10:39:36+05:30", day(kind="today"), tm(kind="part_of_day", part="evening")) \
        == "2026-10-15T18:00:00+05:30"


def test_avt004_tomorrow_evening():
    assert r("2026-10-14T13:19:21+05:30", day(kind="tomorrow"), tm(kind="part_of_day", part="evening")) \
        == "2026-10-15T18:00:00+05:30"


def test_avt017_the_26th():
    assert r("2026-10-15T18:28:03+05:30", day(kind="explicit_date", day_of_month=26)) == "2026-10-26T11:00:00+05:30"


# --- safety net: day parts read from copied callback words ---
@pytest.mark.parametrize("text,expected", [
    ("I'll call you the day after tomorrow", {"kind": "day_after_tomorrow"}),
    ("Alright, I'll call you back tomorrow", {"kind": "tomorrow"}),
    ("call me on the 4th or 5th", {"kind": "explicit_date", "day_of_month": 4, "month": None}),
    ("after the 4th or 5th of November", {"kind": "explicit_date", "day_of_month": 4, "month": 11}),
    ("I will connect on the 21st, because the 20th is a holiday", {"kind": "explicit_date", "day_of_month": 21,
                                                                    "month": None}),
    ("I'll call you back on Wednesday", {"kind": "weekday", "weekday": "wednesday", "qualifier": "none"}),
    ("shall I call next Monday?", {"kind": "weekday", "weekday": "monday", "qualifier": "next"}),
    ("Should I call next week?", {"kind": "next_week"}),
    ("I'll call you in 2 days", {"kind": "in_n_days", "n": 2}),
    ("I'll connect with you once", None),
])
def test_day_read_from_words(text, expected):
    assert read_day_and_time(text)[0] == expected
