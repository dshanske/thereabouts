"""Whether a venue is open at a local time, from an OpenStreetMap opening_hours value.

Covers the common forms: "24/7", weekday ranges and lists ("Mo-Fr", "Mo,We,Fr"), time
spans with breaks ("08:00-12:00,13:00-18:30"), spans past midnight ("18:00-02:00"),
open ends ("18:00+"), and "off"/"closed". Later rules replace earlier ones for the days
they name, as the specification says. A value using anything else (months, dates, week
numbers, holidays, sunrise, comments) gives None, "don't know", unless the unknown
part is only a public-holiday rule ("PH off"), which is skipped.
"""

import re
from datetime import datetime, timedelta

DAYS = ["Mo", "Tu", "We", "Th", "Fr", "Sa", "Su"]
_TIME = r"(\d{1,2}):(\d{2})"
_SPAN = re.compile(rf"^{_TIME}(?:-{_TIME}|\+)$")


class Unknown(Exception):
    pass


def _days(sel):
    """Set of weekday indexes for "Mo-Fr,Su"."""
    out = set()
    for part in sel.split(","):
        part = part.strip()
        if "-" in part:
            a, b = part.split("-", 1)
            if a not in DAYS or b not in DAYS:
                raise Unknown(part)
            i, j = DAYS.index(a), DAYS.index(b)
            out |= set(range(i, j + 1)) if i <= j else set(range(i, 7)) | set(range(0, j + 1))
        elif part in DAYS:
            out.add(DAYS.index(part))
        else:
            raise Unknown(part)
    return out


def _spans(text):
    """[(start minute, end minute)] with end possibly past 1440 (after midnight)."""
    spans = []
    for part in text.split(","):
        m = _SPAN.match(part.strip())
        if not m:
            raise Unknown(part)
        h1, m1, h2, m2 = m.groups()
        start = int(h1) * 60 + int(m1)
        if h2 is None:  # open end: assume four hours
            end = start + 240
        else:
            end = int(h2) * 60 + int(m2)
            if end <= start:
                end += 1440
        spans.append((start, end))
    return spans


def parse(value):
    """{weekday: [(start, end)]} for a whole week, or raises Unknown."""
    value = (value or "").strip()
    if not value:
        raise Unknown("empty")
    if value == "24/7":
        return {d: [(0, 1440)] for d in range(7)}
    week = {}
    for rule in value.split(";"):
        rule = rule.strip()
        if not rule:
            continue
        if rule.startswith("PH") or rule.startswith("SH"):
            continue  # holidays: not known here
        m = re.match(r"^((?:[A-Z][a-z](?:-[A-Z][a-z])?)(?:,(?:[A-Z][a-z](?:-[A-Z][a-z])?))*)?\s*(.*)$", rule)
        day_sel, rest = m.group(1), m.group(2).strip()
        days = _days(day_sel) if day_sel else set(range(7))
        if rest in ("off", "closed"):
            spans = []
        elif rest == "24/7" or rest == "00:00-24:00":
            spans = [(0, 1440)]
        else:
            spans = _spans(rest)
        for d in days:
            week[d] = spans
    return week


def is_open(value, when):
    """True, False, or None when the value can't be read. `when` is a naive local datetime."""
    try:
        week = parse(value)
    except (Unknown, ValueError, AttributeError):
        return None
    minute = when.hour * 60 + when.minute
    today = when.weekday()
    for start, end in week.get(today, []):
        if start <= minute < end:
            return True
    yesterday = (when - timedelta(days=1)).weekday()
    for start, end in week.get(yesterday, []):
        if end > 1440 and minute < end - 1440:
            return True
    return False


def parse_when(text):
    """A naive local datetime from "2026-11-28T14:30" (seconds and offsets ignored)."""
    text = (text or "").strip()
    if not text:
        return None
    m = re.match(r"^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2})", text)
    if not m:
        raise ValueError("at must look like 2026-11-28T14:30 (local time at the location)")
    return datetime(*map(int, m.groups()))
