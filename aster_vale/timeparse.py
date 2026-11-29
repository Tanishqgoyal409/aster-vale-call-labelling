"""Turn the day/time parts the LLM extracted into a datetime, using workbook rules F1 and F4-F11.

The LLM never writes timestamps. It returns parts such as
    day  = {"kind": "weekday", "weekday": "wednesday", "qualifier": "none"}
    time = {"kind": "part_of_day", "part": "evening"}
and this module does the calendar arithmetic against call_started_at.
"""
import calendar
import re
from datetime import date, datetime, time, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))
WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
MONTHS = {name.lower(): i for i, name in enumerate(calendar.month_name) if name}
DAY_KINDS = ["none", "today", "tomorrow", "day_after_tomorrow", "in_n_days", "weekday", "next_week",
             "explicit_date", "in_one_month", "next_month"]
TIME_KINDS = ["none", "clock", "part_of_day", "in_minutes", "in_hours"]
PARTS_OF_DAY = {"morning": time(10), "lunch": time(13), "afternoon": time(15), "evening": time(18)}
DEFAULT_TIME = time(11)  # F5: an agreed day with no time


def parse_call_time(call_started_at: str) -> datetime:
    """F1: call_started_at is ISO with +05:30; work in Asia/Kolkata. A time without an offset is taken as Asia/Kolkata
    time (never the local time of the machine running this)."""
    dt = datetime.fromisoformat(str(call_started_at).strip())
    return dt.replace(tzinfo=IST) if dt.tzinfo is None else dt.astimezone(IST)


def format_ts(dt: datetime) -> str:
    """ISO 8601 with seconds and the exact +05:30 suffix the scorer expects."""
    return dt.astimezone(IST).strftime("%Y-%m-%dT%H:%M:%S+05:30")


def days_later_at_11(call_dt: datetime, days: int) -> datetime:
    """F7 (+3) and F8 (+1): the call date plus N days, at 11:00."""
    return datetime.combine(call_dt.date() + timedelta(days=days), DEFAULT_TIME, IST)


def add_months(d: date, months: int, day: int) -> date:
    """That day number, N months after d (clamped to the month's length)."""
    y, m = divmod(d.month - 1 + months, 12)
    y, m = d.year + y, m + 1
    return date(y, m, min(day, calendar.monthrange(y, m)[1]))


def resolve_day(day: dict, call_dt: datetime, at: time | None) -> date | None:
    """The calendar day of a day expression. `at` is the time of day, needed for 'this <weekday>' and F6."""
    kind, today = day.get("kind"), call_dt.date()
    if kind == "today":
        return today
    if kind == "tomorrow":
        return today + timedelta(days=1)
    if kind == "day_after_tomorrow":
        return today + timedelta(days=2)
    if kind == "in_n_days":
        n = day.get("n")
        return today + timedelta(days=n) if n is not None and n >= 0 else None
    if kind == "next_week":  # F4: "next week" alone is next Monday
        return today + timedelta(days=7 - today.weekday())
    if kind == "in_one_month":  # F11: same day number next month, clamped
        return add_months(today, 1, today.day)
    if kind == "next_month":  # F11: first day of next month
        return add_months(today, 1, 1)
    if kind == "weekday":
        if day.get("weekday") not in WEEKDAYS:
            return None
        target = WEEKDAYS.index(day["weekday"])
        if day.get("qualifier") == "next":  # F4: that day in the following Monday-Sunday week
            return today + timedelta(days=7 - today.weekday() + target)
        ahead = (target - today.weekday()) % 7
        if day.get("qualifier") == "this":  # F4: today or later, as long as the time is still ahead
            if ahead == 0 and datetime.combine(today, at or DEFAULT_TIME, IST) <= call_dt:
                ahead = 7
            return today + timedelta(days=ahead)
        return today + timedelta(days=ahead or 7)  # F4: a bare weekday is the next strictly future one
    if kind == "explicit_date":
        dom, month, year = day.get("day_of_month"), day.get("month"), day.get("year")
        if dom is None or not 1 <= dom <= 31:
            return None
        if year is not None and month is not None:  # full date: taken as said, even if past (F6)
            try:
                return date(year, month, dom)
            except ValueError:
                return None
        # F6: a day (and month) without a year means its next future occurrence.
        for k in range(13):
            d = add_months(today.replace(day=1), k, 1)
            if (month is None or d.month == month) and dom <= calendar.monthrange(d.year, d.month)[1]:
                d = d.replace(day=dom)
                if datetime.combine(d, at or DEFAULT_TIME, IST) > call_dt:
                    return d
    return None


def resolve(day: dict | None, tm: dict | None, call_dt: datetime) -> datetime | None:
    """Resolve a callback or consultation time. None if it is missing, malformed, or in the past (F6/F9)."""
    try:
        return _resolve(day, tm, call_dt)
    except (OverflowError, ValueError, TypeError):  # e.g. "in 999999999999 days"
        return None


def _resolve(day: dict | None, tm: dict | None, call_dt: datetime) -> datetime | None:
    day, tm = day or {}, tm or {}
    kind = tm.get("kind")

    if kind in ("in_minutes", "in_hours"):  # F10: counted from call_started_at, seconds kept
        n = tm.get("n")
        if n is None or n <= 0:
            return None
        return call_dt + (timedelta(minutes=n) if kind == "in_minutes" else timedelta(hours=n))

    at = None
    if kind == "clock":  # F5: hours 1-7 without AM/PM are PM, 8-11 are AM, 12 is noon; an explicit AM/PM wins
        hour, minute, meridiem = tm.get("hour"), tm.get("minute") or 0, tm.get("meridiem")
        if hour is not None and 0 <= hour <= 23 and 0 <= minute <= 59:
            if meridiem == "am" and hour == 12:
                hour = 0
            elif (meridiem == "pm" and hour < 12) or (meridiem not in ("am", "pm") and 1 <= hour <= 7):
                hour += 12
            at = time(hour, minute)
    elif kind == "part_of_day":
        at = PARTS_OF_DAY.get(tm.get("part"))
    if kind in ("clock", "part_of_day") and at is None:
        return None

    if (day.get("kind") or "none") == "none":
        if at is None:
            return None
        candidate = datetime.combine(call_dt.date(), at, IST)  # F5: a time alone is today if still ahead
        return candidate if candidate > call_dt else candidate + timedelta(days=1)

    d = resolve_day(day, call_dt, at)
    if d is None:
        return None
    result = datetime.combine(d, at or DEFAULT_TIME, IST)
    return result if result > call_dt else None  # F6/F9: past times are rejected, not repaired


def read_day_and_time(text: str) -> tuple[dict | None, dict | None]:
    """Safety net: the day and time parts named in copied words, for when the model copied them but left the parts
    empty. The day is the first one mentioned (the earliest of 'the 9th or 10th'); the time is a part of day or an
    'at N' clock time. None for a part that is not mentioned."""
    s = (text or "").lower()
    day = None
    date_match = re.search(r"\b(\d{1,2})(?:st|nd|rd|th)\b", s)
    weekday_match = re.search(r"\b(?:(this|next)\s+)?(" + "|".join(WEEKDAYS) + r")\b", s)
    in_days_match = re.search(r"\bin (\d{1,2}) days?\b", s)
    if "day after tomorrow" in s:
        day = {"kind": "day_after_tomorrow"}
    elif "tomorrow" in s:
        day = {"kind": "tomorrow"}
    elif date_match and 1 <= int(date_match.group(1)) <= 31:
        month = re.search(r"\b(" + "|".join(MONTHS) + r")\b", s[date_match.end():])
        day = {"kind": "explicit_date", "day_of_month": int(date_match.group(1)),
               "month": MONTHS[month.group(1)] if month else None}
    elif weekday_match:
        day = {"kind": "weekday", "weekday": weekday_match.group(2), "qualifier": weekday_match.group(1) or "none"}
    elif "next week" in s:
        day = {"kind": "next_week"}
    elif in_days_match:
        day = {"kind": "in_n_days", "n": int(in_days_match.group(1))}

    tm = None
    part = next((part for word, part in (("morning", "morning"), ("lunch", "lunch"), ("afternoon", "afternoon"),
                                          ("evening", "evening"), ("tonight", "evening")) if word in s), None)
    clock_match = re.search(r"\bat (\d{1,2})(?::(\d{2}))?\s*(am|pm)?\b", s)
    if part:
        tm = {"kind": "part_of_day", "part": part}
    elif clock_match and 0 <= int(clock_match.group(1)) <= 23:
        tm = {"kind": "clock", "hour": int(clock_match.group(1)), "minute": int(clock_match.group(2) or 0),
              "meridiem": clock_match.group(3)}
    return day, tm
