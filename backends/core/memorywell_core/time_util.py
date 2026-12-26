"""UTC time and ISO timestamp helpers matching C# DateTimeOffset output."""

from __future__ import annotations

import calendar
import datetime as dt


def utc_now() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


def iso(value: dt.datetime) -> str:
    """Serialize as a seven-digit fractional offset timestamp (``O`` format)."""

    aware = value if value.tzinfo is not None else value.replace(tzinfo=dt.UTC)
    offset = aware.utcoffset() or dt.timedelta(0)
    total_minutes = int(offset.total_seconds() // 60)
    sign = "+" if total_minutes >= 0 else "-"
    total_minutes = abs(total_minutes)
    hours, minutes = divmod(total_minutes, 60)
    return f"{aware:%Y-%m-%dT%H:%M:%S}.{aware.microsecond:06d}0{sign}{hours:02d}:{minutes:02d}"


def parse_iso(value: str | None) -> dt.datetime | None:
    if value is None or not value.strip():
        return None
    try:
        parsed = dt.datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt.UTC)
    return parsed


def compact_date(value: dt.datetime) -> str:
    return value.strftime("%Y%m%d")


def add_months(value: dt.datetime, months: int) -> dt.datetime:
    month_index = value.month - 1 + months
    year = value.year + month_index // 12
    month = month_index % 12 + 1
    day = min(value.day, calendar.monthrange(year, month)[1])
    return value.replace(year=year, month=month, day=day)
