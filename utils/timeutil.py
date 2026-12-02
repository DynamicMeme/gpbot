"""Parsing human-friendly times like "in 2h", "tomorrow 9am" or "friday 8:30pm"."""
import re
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

_UNITS = {
    "s": 1, "sec": 1, "secs": 1, "second": 1, "seconds": 1,
    "m": 60, "min": 60, "mins": 60, "minute": 60, "minutes": 60,
    "h": 3600, "hr": 3600, "hrs": 3600, "hour": 3600, "hours": 3600,
    "d": 86400, "day": 86400, "days": 86400,
    "w": 604800, "wk": 604800, "wks": 604800, "week": 604800, "weeks": 604800,
}
_DUR_PART = re.compile(r"(\d+(?:\.\d+)?)\s*([a-z]+)")
_DUR_FULL = re.compile(r"^(?:\d+(?:\.\d+)?\s*[a-z]+\s*)+$")

_WEEKDAYS = {
    "mon": 0, "monday": 0, "tue": 1, "tues": 1, "tuesday": 1, "wed": 2, "wednesday": 2,
    "thu": 3, "thur": 3, "thurs": 3, "thursday": 3, "fri": 4, "friday": 4,
    "sat": 5, "saturday": 5, "sun": 6, "sunday": 6,
}
_MONTHS = {
    "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3, "apr": 4, "april": 4,
    "may": 5, "jun": 6, "june": 6, "jul": 7, "july": 7, "aug": 8, "august": 8,
    "sep": 9, "sept": 9, "september": 9, "oct": 10, "october": 10,
    "nov": 11, "november": 11, "dec": 12, "december": 12,
}

_TIME_AMPM = re.compile(r"\b(\d{1,2})(?::(\d{2}))?\s*(am|pm|a|p)\b")
_TIME_24 = re.compile(r"\b([01]?\d|2[0-3]):([0-5]\d)\b")
_TIME_WORD = re.compile(r"\b(noon|midnight)\b")
_DATE_ISO = re.compile(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b")
_DATE_US = re.compile(r"\b(\d{1,2})/(\d{1,2})(?:/(\d{2,4}))?\b")
_DATE_MONTH = re.compile(
    r"\b(" + "|".join(sorted(_MONTHS, key=len, reverse=True)) + r")\.?\s+(\d{1,2})(?:st|nd|rd|th)?(?:,?\s+(\d{4}))?\b"
)
_DATE_REL = re.compile(r"\b(today|tonight|tomorrow|tmrw|tmr)\b")
_DATE_WEEKDAY = re.compile(r"\b(next\s+)?(" + "|".join(sorted(_WEEKDAYS, key=len, reverse=True)) + r")\b")
_FILLER = re.compile(r"\b(at|on|this|the|of|@)\b|[,.]")

DEFAULT_TIME = time(9, 0)


def parse_duration(text: str) -> timedelta | None:
    """'2h30m', '90 minutes', 'in 3 days', '1 week 2 days' -> timedelta. None if not a duration."""
    t = text.lower().strip()
    t = re.sub(r"^in\s+", "", t)
    t = re.sub(r"\band\b|,", " ", t).strip()
    if not t or not _DUR_FULL.match(t):
        return None
    total = 0.0
    for amount, unit in _DUR_PART.findall(t):
        if unit not in _UNITS:
            return None
        total += float(amount) * _UNITS[unit]
    if total <= 0:
        return None
    return timedelta(seconds=total)


def _parse_time(t: str) -> tuple[time | None, str]:
    m = _TIME_AMPM.search(t)
    if m:
        hour, minute, suffix = int(m.group(1)), int(m.group(2) or 0), m.group(3)
        if not 1 <= hour <= 12 or minute > 59:
            raise ValueError("That time doesn't look right.")
        hour = hour % 12 + (12 if suffix.startswith("p") else 0)
        return time(hour, minute), t[: m.start()] + " " + t[m.end():]
    m = _TIME_24.search(t)
    if m:
        return time(int(m.group(1)), int(m.group(2))), t[: m.start()] + " " + t[m.end():]
    m = _TIME_WORD.search(t)
    if m:
        return (time(12, 0) if m.group(1) == "noon" else time(0, 0)), t[: m.start()] + " " + t[m.end():]
    return None, t


def _parse_date(t: str, today: date) -> tuple[date | None, bool, str]:
    """Returns (date, explicit_year_or_relative, remaining_text)."""
    m = _DATE_ISO.search(t)
    if m:
        d = date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        return d, True, t[: m.start()] + " " + t[m.end():]
    m = _DATE_US.search(t)
    if m:
        year = m.group(3)
        if year:
            year = int(year) + (2000 if len(year) == 2 else 0)
        d = date(year or today.year, int(m.group(1)), int(m.group(2)))
        return d, bool(year), t[: m.start()] + " " + t[m.end():]
    m = _DATE_MONTH.search(t)
    if m:
        year = int(m.group(3)) if m.group(3) else None
        d = date(year or today.year, _MONTHS[m.group(1)], int(m.group(2)))
        return d, bool(year), t[: m.start()] + " " + t[m.end():]
    m = _DATE_REL.search(t)
    if m:
        word = m.group(1)
        d = today if word in ("today", "tonight") else today + timedelta(days=1)
        return d, True, t[: m.start()] + " " + t[m.end():]
    m = _DATE_WEEKDAY.search(t)
    if m:
        target = _WEEKDAYS[m.group(2)]
        days_ahead = (target - today.weekday()) % 7
        if m.group(1) and days_ahead == 0:
            days_ahead = 7
        return today + timedelta(days=days_ahead), False, t[: m.start()] + " " + t[m.end():]
    return None, False, t


def parse_when(text: str, tz: ZoneInfo, now: datetime | None = None) -> datetime:
    """Parse a relative or absolute time in the given zone. Returns an aware UTC datetime.

    Raises ValueError with a user-facing message if the text can't be understood.
    """
    now = (now or datetime.now(timezone.utc)).astimezone(tz)

    duration = parse_duration(text)
    if duration is not None:
        return (now + duration).astimezone(timezone.utc)

    t = " " + text.lower().strip() + " "
    tod, t = _parse_time(t)
    try:
        day, fixed, t = _parse_date(t, now.date())
    except ValueError:
        raise ValueError("That date doesn't exist.") from None

    leftover = _FILLER.sub(" ", t).replace("next", " ").strip()
    if leftover or (tod is None and day is None):
        raise ValueError(
            "I couldn't understand that time. Try something like `in 2h`, `30m`, `tomorrow 9am`, "
            "`friday 8:30pm`, `12/25 6pm` or `2026-12-25 18:00`."
        )

    if tod is None:
        tod = time(20, 0) if "tonight" in text.lower() else DEFAULT_TIME

    if day is None:
        day = now.date()
        candidate = datetime.combine(day, tod, tzinfo=tz)
        if candidate <= now:
            candidate += timedelta(days=1)
    else:
        candidate = datetime.combine(day, tod, tzinfo=tz)
        if candidate <= now and not fixed:
            # "12/25" or "friday" that already passed -> next occurrence.
            if _DATE_WEEKDAY.search(text.lower()):
                candidate += timedelta(days=7)
            else:
                try:
                    candidate = candidate.replace(year=candidate.year + 1)
                except ValueError:  # Feb 29 -> no Feb 29 next year
                    candidate = candidate.replace(year=candidate.year + 1, day=28)

    return candidate.astimezone(timezone.utc)


def discord_ts(dt: datetime, style: str = "F") -> str:
    """Discord timestamp markup; renders in each viewer's own time zone."""
    return f"<t:{int(dt.timestamp())}:{style}>"


def format_duration(seconds: float) -> str:
    seconds = int(seconds)
    days, rem = divmod(seconds, 86400)
    hours, rem = divmod(rem, 3600)
    minutes = rem // 60
    parts = []
    if days:
        parts.append(f"{days}d")
    if hours:
        parts.append(f"{hours}h")
    if minutes or not parts:
        parts.append(f"{minutes}m")
    return " ".join(parts)
