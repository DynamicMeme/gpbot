from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from utils.timeutil import format_duration, parse_duration, parse_when

NY = ZoneInfo("America/New_York")
# Tuesday 2026-12-01 15:00 in New York
NOW = datetime(2026, 12, 1, 15, 0, tzinfo=NY)


def local(text):
    return parse_when(text, NY, NOW).astimezone(NY).replace(tzinfo=None)


@pytest.mark.parametrize("text,expected", [
    ("10m", timedelta(minutes=10)),
    ("in 2h", timedelta(hours=2)),
    ("2h30m", timedelta(hours=2, minutes=30)),
    ("1 day 3 hours", timedelta(days=1, hours=3)),
    ("90 minutes", timedelta(minutes=90)),
    ("1.5h", timedelta(minutes=90)),
    ("2 weeks", timedelta(weeks=2)),
    ("1h and 5m", timedelta(hours=1, minutes=5)),
])
def test_durations(text, expected):
    assert parse_duration(text) == expected
    assert parse_when(text, NY, NOW) == (NOW + expected).astimezone(timezone.utc)


@pytest.mark.parametrize("text", ["tomorrow", "pizza", "5", "", "10 bananas"])
def test_not_durations(text):
    assert parse_duration(text) is None


@pytest.mark.parametrize("text,expected", [
    ("tomorrow 9am", datetime(2026, 12, 2, 9, 0)),
    ("tomorrow at 21:30", datetime(2026, 12, 2, 21, 30)),
    ("tomorrow", datetime(2026, 12, 2, 9, 0)),
    ("8pm", datetime(2026, 12, 1, 20, 0)),
    ("9am", datetime(2026, 12, 2, 9, 0)),  # already past today -> tomorrow
    ("tonight", datetime(2026, 12, 1, 20, 0)),
    ("today 5:45pm", datetime(2026, 12, 1, 17, 45)),
    ("friday 8pm", datetime(2026, 12, 4, 20, 0)),
    ("Friday at 8:30 PM", datetime(2026, 12, 4, 20, 30)),
    ("tuesday 8pm", datetime(2026, 12, 1, 20, 0)),  # today, still ahead
    ("tuesday 9am", datetime(2026, 12, 8, 9, 0)),   # today but passed -> next week
    ("next tuesday 8pm", datetime(2026, 12, 8, 20, 0)),
    ("12/25 6pm", datetime(2026, 12, 25, 18, 0)),
    ("1/5", datetime(2027, 1, 5, 9, 0)),  # past this year -> next year
    ("dec 31 11:59pm", datetime(2026, 12, 31, 23, 59)),
    ("January 2nd at noon", datetime(2027, 1, 2, 12, 0)),
    ("2027-03-14 18:00", datetime(2027, 3, 14, 18, 0)),
    ("midnight", datetime(2026, 12, 2, 0, 0)),
])
def test_absolute(text, expected):
    assert local(text) == expected


@pytest.mark.parametrize("text", ["blah", "2/30", "13pm", "friday pizza", "2026-02-30 10:00"])
def test_bad(text):
    with pytest.raises(ValueError):
        parse_when(text, NY, NOW)


def test_format_duration():
    assert format_duration(0) == "0m"
    assert format_duration(3661) == "1h 1m"
    assert format_duration(90000) == "1d 1h"
