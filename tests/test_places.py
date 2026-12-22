import asyncio
from datetime import datetime, timedelta, timezone

import pytest

import cogs.places as places_mod
from cogs.places import COORDS, announcement, distance_m, evaluate, transitions
from utils.db import JsonStore

HOME = (42.7000, -78.8000)


def north(meters):
    """A point this many meters north of HOME."""
    return HOME[0] + meters / 111_195, HOME[1]


def place(**kw):
    return {"lat": HOME[0], "lon": HOME[1], "radius": 150, "notify": "both", "inside": True, "outside_fixes": 0, **kw}


def test_distance():
    assert distance_m(*HOME, *north(1000)) == pytest.approx(1000, abs=1)


@pytest.mark.parametrize("meters,accuracy,expected", [
    (100, 10, True),
    (190, 10, None),     # past the radius but inside the margin: undecided
    (260, 10, False),
    (260, 80, None),     # could still be inside the margin given its accuracy
    (5, 900, None),      # too rough to trust
])
def test_evaluate(meters, accuracy, expected):
    assert evaluate(place(), *north(meters), accuracy) == expected


def test_arrive_once_leave_after_two_fixes():
    ps = {"Home": place(inside=False)}
    assert transitions(ps, *north(20), 10) == [("Home", True)]
    assert transitions(ps, *north(30), 10) == []
    assert transitions(ps, *north(400), 10) == []           # one stray fix outside
    assert transitions(ps, *north(40), 10) == []            # back inside: nothing posted
    assert transitions(ps, *north(400), 10) == []
    assert transitions(ps, *north(900), 10) == [("Home", False)]
    assert transitions(ps, *north(2000), 10) == []


def test_first_fix_only_learns_state():
    ps = {"Home": place(inside=None)}
    assert transitions(ps, *north(20), 10) == [] and ps["Home"]["inside"] is True


def test_notify_filter():
    ps = {"A": place(inside=False, notify="leave"), "B": place(inside=False, notify="arrive")}
    assert transitions(ps, *north(10), 5) == [("B", True)]
    transitions(ps, *north(1000), 5)
    assert transitions(ps, *north(1000), 5) == [("A", False)]


def test_announcement_shows_time_only_for_late_fixes():
    now = datetime(2026, 12, 21, 18, 0, tzinfo=timezone.utc)
    assert announcement("Work", True, now, now) == f"📍 **{places_mod.PERSON}** arrived at **Work**"
    assert "<t:" in announcement("Work", False, now - timedelta(minutes=20), now)


def test_coords_pattern():
    assert COORDS.match("42.70, -78.8").groups() == ("42.70", "-78.8")
    assert not COORDS.match("6035 South Park Ave")


def test_location_event_posts_to_channel(tmp_path, monkeypatch):
    st = JsonStore("places")
    st.path = tmp_path / "places.json"
    monkeypatch.setattr(places_mod, "_places", st)

    async def channel_setting(gid, key, default=None):
        return 5 if key == "places_channel_id" else default
    monkeypatch.setattr(places_mod.guild_settings, "get", channel_setting)

    class Channel:
        sent = []

        async def send(self, text, **k):
            self.sent.append(text)

    class Bot:
        def get_channel(self, id):
            return Channel() if id == 5 else None

    cog = object.__new__(places_mod.Places)
    cog.bot = Bot()

    async def go():
        async with st.edit() as d:
            d["1"] = {"Home": place(inside=False)}
        now = datetime.now(timezone.utc)
        await cog.on_location_update(*north(10), 8.0, now)
        await cog.on_location_update(*north(12), 8.0, now)
        assert (await st.read())["1"]["Home"]["inside"] is True
    asyncio.run(go())
    assert Channel.sent == [f"📍 **{places_mod.PERSON}** arrived at **Home**"]
