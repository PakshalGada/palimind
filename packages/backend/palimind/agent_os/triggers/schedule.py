"""Schedule parsing for triggers.

Supports ISO one-shot timestamps, simple intervals (``15m``, ``every 2h``,
``1d``, ``1w``) and five-field cron (``minute hour day-of-month month
day-of-week``).  Cron supports ``*``, lists, ranges and ``/step``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

_INTERVAL_RE = re.compile(
    r"^(?:every\s+)?(\d+)\s*"
    r"(s|sec|secs|second|seconds|m|min|mins|minute|minutes|"
    r"h|hr|hrs|hour|hours|d|day|days|w|week|weeks)$",
    re.I,
)
_MONTHS = {
    "jan": 1,
    "feb": 2,
    "mar": 3,
    "apr": 4,
    "may": 5,
    "jun": 6,
    "jul": 7,
    "aug": 8,
    "sep": 9,
    "oct": 10,
    "nov": 11,
    "dec": 12,
}
_WEEKDAYS = {
    "sun": 0,
    "mon": 1,
    "tue": 2,
    "wed": 3,
    "thu": 4,
    "fri": 5,
    "sat": 6,
}


@dataclass(frozen=True)
class CronSchedule:
    minutes: frozenset[int]
    hours: frozenset[int]
    days: frozenset[int]
    months: frozenset[int]
    weekdays: frozenset[int]
    any_day: bool
    any_weekday: bool

    def matches_day(self, value: datetime) -> bool:
        if value.month not in self.months:
            return False
        day_ok = value.day in self.days
        weekday_ok = ((value.weekday() + 1) % 7) in self.weekdays
        if self.any_day and self.any_weekday:
            return True
        if self.any_day:
            return weekday_ok
        if self.any_weekday:
            return day_ok
        return day_ok or weekday_ok


def _parse_field(text: str, minimum: int, maximum: int, names: dict[str, int] | None = None) -> tuple[frozenset[int], bool]:
    text = str(text or "*").strip().lower()
    names = names or {}
    any_value = text in ("*", "?")
    values: set[int] = set()
    for part in text.split(","):
        part = part.strip()
        if not part:
            continue
        step = 1
        if "/" in part:
            base, _, raw_step = part.partition("/")
            try:
                step = max(1, int(raw_step))
            except ValueError:
                step = 1
            part = base or "*"
        if part in ("*", "?"):
            start, end = minimum, maximum
        elif "-" in part:
            raw_start, _, raw_end = part.partition("-")
            start = _field_value(raw_start, names, minimum)
            end = _field_value(raw_end, names, maximum)
        else:
            value = _field_value(part, names, minimum)
            if "/" in text and part == text.split("/")[0]:
                start, end = value, maximum
            else:
                start, end = value, value
        if end < start:
            start, end = end, start
        for value in range(start, end + 1, step):
            if minimum <= value <= maximum:
                values.add(value)
    return frozenset(values or {minimum}), any_value


def _field_value(text: str, names: dict[str, int], fallback: int) -> int:
    text = str(text or "").strip().lower()
    if text in names:
        return names[text]
    try:
        return int(text)
    except ValueError:
        return fallback


def parse_cron(expression: str) -> CronSchedule | None:
    fields = str(expression or "").split()
    if len(fields) != 5:
        return None
    minutes, _ = _parse_field(fields[0], 0, 59)
    hours, _ = _parse_field(fields[1], 0, 23)
    days, any_day = _parse_field(fields[2], 1, 31)
    months, _ = _parse_field(fields[3], 1, 12, _MONTHS)
    weekdays, any_weekday = _parse_field(fields[4], 0, 6, _WEEKDAYS)
    if not minutes or not hours or not days or not months or not weekdays:
        return None
    return CronSchedule(
        minutes=minutes,
        hours=hours,
        days=days,
        months=months,
        weekdays=weekdays,
        any_day=any_day,
        any_weekday=any_weekday,
    )


def _parse_interval(expression: str) -> timedelta | None:
    match = _INTERVAL_RE.match(str(expression or "").strip())
    if not match:
        return None
    amount = max(1, int(match.group(1)))
    unit = match.group(2).lower()[0]
    return {
        "s": timedelta(seconds=amount),
        "m": timedelta(minutes=amount),
        "h": timedelta(hours=amount),
        "d": timedelta(days=amount),
        "w": timedelta(weeks=amount),
    }[unit]


def _parse_iso(expression: str) -> datetime | None:
    text = str(expression or "").strip()
    if not text:
        return None
    try:
        value = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def next_fire(expression: str, after: datetime | None = None) -> datetime | None:
    after = (after or datetime.now(UTC)).astimezone(UTC)
    interval = _parse_interval(expression)
    if interval is not None:
        return after + interval
    one_shot = _parse_iso(expression)
    if one_shot is not None:
        return one_shot if one_shot > after else None
    cron = parse_cron(expression)
    if cron is None:
        return None
    # Search day by day, then the allowed hours/minutes on each day.
    candidate = after.replace(second=0, microsecond=0) + timedelta(minutes=1)
    for _ in range(400):
        if cron.matches_day(candidate):
            for hour in sorted(cron.hours):
                if hour < candidate.hour:
                    continue
                for minute in sorted(cron.minutes):
                    value = candidate.replace(hour=hour, minute=minute)
                    if value > after:
                        return value
        candidate = (candidate + timedelta(days=1)).replace(hour=0, minute=0)
    return None


def next_fire_iso(expression: str, after: datetime | None = None) -> str | None:
    value = next_fire(expression, after)
    return value.isoformat().replace("+00:00", "Z") if value else None


def describe(expression: str) -> str:
    text = str(expression or "").strip()
    interval = _parse_interval(text)
    if interval is not None:
        return f"every {text.lower().replace('every', '', 1).strip()}"
    if _parse_iso(text) is not None:
        return "once"
    if parse_cron(text) is not None:
        return f"cron {text}"
    return text or "no schedule"
