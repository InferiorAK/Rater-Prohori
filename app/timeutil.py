"""Timestamp parsing and Dhaka-clock helpers (whole seconds everywhere)."""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone

DHAKA = timezone(timedelta(hours=6))
TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+06:00$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def parse_ts(value: object) -> datetime | None:
    """Return an aware datetime if *value* is exactly YYYY-MM-DDTHH:MM:SS+06:00."""
    if not isinstance(value, str) or not TS_RE.match(value):
        return None
    try:
        return datetime.strptime(value, "%Y-%m-%dT%H:%M:%S+06:00").replace(tzinfo=DHAKA)
    except ValueError:
        return None


def parse_date(value: object) -> date | None:
    if not isinstance(value, str) or not DATE_RE.match(value):
        return None
    try:
        return datetime.strptime(value, "%Y-%m-%d").date()
    except ValueError:
        return None


def dhaka_hour(ts: datetime) -> int:
    return ts.astimezone(DHAKA).hour


def dhaka_date(ts: datetime) -> date:
    return ts.astimezone(DHAKA).date()


def whole_minutes_between(earlier: datetime, later: datetime) -> int:
    """floor((later - earlier) / 60 seconds)."""
    return int((later - earlier).total_seconds() // 60)


def within_window(ts: datetime, t: datetime, minutes: int) -> bool:
    """ts in [t - minutes, t], both ends included."""
    delta = (t - ts).total_seconds()
    return 0 <= delta <= minutes * 60
