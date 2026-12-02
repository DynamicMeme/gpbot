from datetime import datetime, timezone

from cogs.scheduler import _is_due


def item(**kw):
    base = {"time": "15:00", "frequency": "daily", "day_of_week": None, "last_run_date": None}
    base.update(kw)
    return base


def test_legacy_items_stay_utc():
    now = datetime(2026, 12, 1, 15, 0, 10, tzinfo=timezone.utc)
    assert _is_due(item(), now)
    assert not _is_due(item(last_run_date="2026-12-01"), now)


def test_timezone_items_use_local_time():
    # 15:00 in New York (EST, UTC-5) is 20:00 UTC
    assert not _is_due(item(tz="America/New_York"), datetime(2026, 12, 1, 15, 0, tzinfo=timezone.utc))
    assert _is_due(item(tz="America/New_York"), datetime(2026, 12, 1, 20, 0, tzinfo=timezone.utc))


def test_weekly_uses_local_weekday():
    # Monday 23:30 in New York is Tuesday 04:30 UTC
    now = datetime(2026, 12, 1, 4, 30, tzinfo=timezone.utc)
    assert _is_due(item(time="23:30", frequency="weekly", day_of_week=0, tz="America/New_York"), now)
    assert not _is_due(item(time="23:30", frequency="weekly", day_of_week=1, tz="America/New_York"), now)
