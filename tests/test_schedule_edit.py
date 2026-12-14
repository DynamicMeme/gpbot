import asyncio
from types import SimpleNamespace

import pytest
from discord import app_commands

from cogs.post_schedule import DAY_CHOICES, FREQUENCY_CHOICES, build_schedule_changes
from utils import storage

DAILY, WEEKLY = FREQUENCY_CHOICES
MONDAY, TUESDAY = DAY_CHOICES[0], DAY_CHOICES[1]
INTERACTION = SimpleNamespace(guild_id=1)


def changes(item, frequency=None, time=None, day=None):
    return asyncio.run(build_schedule_changes(INTERACTION, item, frequency, time, day))


def post(**kw):
    base = {"frequency": "daily", "day_of_week": None, "time": "15:00", "last_run_date": "2026-12-14"}
    base.update(kw)
    return base


def test_new_time_uses_server_timezone_and_resets_last_run(monkeypatch):
    monkeypatch.setenv("TZ", "America/New_York")
    c, err = changes(post(), time="18:30")
    assert err is None
    assert c["time"] == "18:30" and c["tz"] == "America/New_York" and c["last_run_date"] is None


def test_bad_time():
    _, err = changes(post(), time="25:00")
    assert "Invalid time" in err


def test_switch_to_weekly_needs_day():
    _, err = changes(post(), frequency=WEEKLY)
    assert "need a `day`" in err
    c, err = changes(post(), frequency=WEEKLY, day=MONDAY)
    assert err is None and c["frequency"] == "weekly" and c["day_of_week"] == 0 and c["last_run_date"] is None


def test_day_on_daily_schedule_is_refused():
    _, err = changes(post(), day=MONDAY)
    assert "daily" in err


def test_change_day_of_weekly():
    c, err = changes(post(frequency="weekly", day_of_week=0), day=TUESDAY)
    assert err is None and c["day_of_week"] == 1


def test_switch_to_daily_clears_day():
    c, err = changes(post(frequency="weekly", day_of_week=3), frequency=DAILY)
    assert err is None and c["frequency"] == "daily" and c["day_of_week"] is None


def test_no_timing_change_keeps_last_run():
    c, err = changes(post(frequency="weekly", day_of_week=0), day=MONDAY)
    assert err is None and "last_run_date" not in c


def test_update_item(tmp_path, monkeypatch):
    monkeypatch.setattr(storage, "DATA_PATH", tmp_path / "schedules.json")

    async def run():
        await storage.add_item(1, "posts", {"id": "a", "name": "one", "message": "hi"})
        await storage.add_item(1, "posts", {"id": "b", "name": "two", "message": "yo"})
        updated, err = await storage.update_item(1, "posts", "a", {"name": "uno", "message": "hello"})
        assert err is None and updated["name"] == "uno" and updated["message"] == "hello"
        _, err = await storage.update_item(1, "posts", "a", {"name": "two"})
        assert "already named" in err
        _, err = await storage.update_item(1, "posts", "missing", {"message": "x"})
        assert "no longer exists" in err
        return await storage.list_items(1, "posts")

    items = asyncio.run(run())
    assert [i["name"] for i in items] == ["uno", "two"]
