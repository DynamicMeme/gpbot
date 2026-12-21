import asyncio
from datetime import datetime, timedelta, timezone

import discord
import pytest

import cogs.ebay as cog_mod
from cogs.ebay import (Ebay, describe_watch, matches, next_track_check, pick_new, title_link,
                       watch_interval_minutes)
from utils import ebay
from utils.db import JsonStore
from utils.ebay import EbayError, ItemNotFound, Listing, RateLimited

NOW = datetime(2026, 12, 21, 18, 0, tzinfo=timezone.utc)
TS = NOW.timestamp()


def listing(id="111111111", title="Thinkpad X230", price=50.0, end_min=None, created_min=0, **kw):
    return Listing(id=id, title=title, price=price, is_auction=kw.pop("is_auction", True),
                   end=NOW + timedelta(minutes=end_min) if end_min is not None else None,
                   created=NOW + timedelta(minutes=created_min), **kw)


def make_watch(**kw):
    w = {"id": 1, "user_id": 7, "guild_id": 1, "channel_id": 2, "dm": False, "failures": 0,
         "query": "x230", "kind": "auction", "min_price": None, "max_price": 100, "exclude": [],
         "ending_minutes": 15, "created": TS - 60, "seen": {}, "pending": {}, "next_new": TS, "next_ending": TS}
    return {**w, **kw}


def make_track(**kw):
    t = {"id": 1, "user_id": 7, "guild_id": 1, "channel_id": 2, "dm": False, "failures": 0,
         "item_id": "111111111", "title": "Thing", "price": 50.0, "bids": 1, "end": TS + 7200, "auction": True,
         "ending_minutes": 15, "ending_sent": False, "next_check": TS}
    return {**t, **kw}


class FakeClient:
    def __init__(self, newest=(), ending=(), items=None, error=None):
        self.newest, self.ending, self.items, self.error, self.calls = list(newest), list(ending), items or {}, error, 0

    async def search(self, *a, end_before=None, **k):
        self.calls += 1
        if self.error:
            raise self.error
        found = [i for i in self.ending if i.end <= end_before] if end_before else self.newest
        return len(found), found

    async def item(self, item_id):
        self.calls += 1
        if self.error:
            raise self.error
        found = self.items.get(item_id)
        if found is None:
            raise ItemNotFound("gone")
        if isinstance(found, Exception):
            raise found
        return found


@pytest.fixture
def cog(tmp_path, monkeypatch):
    st = JsonStore("ebay")
    st.path = tmp_path / "ebay.json"
    monkeypatch.setattr(cog_mod, "_ebay", st)
    c = object.__new__(Ebay)
    c.store, c.sent, c.paused_until = st, [], 0.0

    async def deliver(kind, alert, text, embeds):
        c.sent.append((text, [e.title for e in embeds]))
    c._deliver = deliver
    return c


async def seed(cog, **data):
    async with cog.store.edit() as d:
        d.update({"watches": [], "tracks": [], **data})


# --- parsing and links ---

def test_parse_auction_with_buy_now():
    i = ebay.parse_listing({
        "itemId": "v1|198868557943|0", "title": "T", "buyingOptions": ["AUCTION", "FIXED_PRICE"],
        "price": {"value": "90.00"}, "currentBidPrice": {"value": "56.00"}, "bidCount": 4,
        "itemEndDate": "2026-12-21T18:34:30.000Z", "shippingOptions": [{"shippingCostType": "CALCULATED"}]})
    assert (i.id, i.price, i.buy_now, i.bids, i.shipping) == ("198868557943", 56.0, 90.0, 4, None)
    assert i.end == datetime(2026, 12, 21, 18, 34, 30, tzinfo=timezone.utc)


def test_out_of_stock_counts_as_ended():
    i = ebay.parse_listing({"title": "T", "estimatedAvailabilities": [{"estimatedAvailabilityStatus": "OUT_OF_STOCK"}]})
    assert i.ended(NOW)


@pytest.mark.parametrize("text,expected", [
    ("https://www.ebay.com/itm/198868557943?_skw=x&hash=item2", "198868557943"),
    ("https://www.ebay.com/itm/Some-Title/198868557943", "198868557943"),
    ("<ebay.com/itm/198868557943>", "198868557943"),
    ("198868557943", "198868557943"),
    ("https://evil.com/itm/198868557943", None),
    ("https://notebay.com/itm/198868557943", None),
    ("https://www.ebay.com/sch/i.html?_nkw=x", None),
])
def test_item_id_from(text, expected):
    assert ebay.item_id_from(text) == expected


def test_resolve_refuses_other_hosts():
    for url in ("https://example.com/x", "http://ebay.us/abc", "https://ebay.us.evil.com/a", "http://127.0.0.1:8787/"):
        assert asyncio.run(ebay.resolve_item_id(url)) is None


def test_filters():
    assert ebay.build_filter("auction", None, 150) == "buyingOptions:{AUCTION},price:[..150.00],priceCurrency:USD"
    assert "price:[10.00]" in ebay.build_filter("both", 10, None)
    assert ebay.build_filter("bin", None, None, NOW).endswith("itemEndDate:[..2026-12-21T18:00:00Z]")


# --- logic ---

def test_matches_price_and_excludes():
    w = make_watch(min_price=10, exclude=["parts", "for repair"])
    assert matches(w, listing())
    assert not matches(w, listing(price=101)) and not matches(w, listing(price=5))
    assert not matches(w, listing(title="X230 PARTS only")) and not matches(w, listing(title="x230 For Repair"))
    assert matches(w, listing(title="x230 counterparts"))


def test_pick_new_only_announces_once_and_not_old_listings():
    w = make_watch()
    items = [listing("1" * 9), listing("2" * 9, created_min=-500)]
    assert [i.id for i in pick_new(w, items, TS)] == ["1" * 9]
    assert pick_new(w, items, TS + 600) == []
    pick_new(w, items, TS + 13 * 86400)
    assert pick_new(w, items, TS + 26 * 86400) == []  # still listed, so still remembered


def test_interval_stays_in_budget():
    assert watch_interval_minutes(1, 0) == 10 and watch_interval_minutes(20, 5) == 10
    for watches in (40, 80, 120):
        m = watch_interval_minutes(watches, 5)
        assert m > 10 and watches * 1440 / m + watches * 24 + 5 * 60 <= 4500


def test_track_checks_line_up_with_alert_and_end():
    assert next_track_check(make_track(end=TS + 20 * 60), TS) == TS + 300
    assert next_track_check(make_track(end=TS + 17 * 60), TS) == TS + 120
    assert next_track_check(make_track(end=TS + 120, ending_sent=True), TS) == TS + 180
    assert next_track_check(make_track(end=None), TS) == TS + 3600


def test_text():
    assert describe_watch(make_watch(min_price=10, exclude=["parts"])) == "“x230” · auctions · $10.00–$100.00 · not: parts"
    assert title_link("[NEW] x", "1").startswith("[(NEW) x](")


# --- background checks ---

def test_watch_new_and_ending_flow(cog):
    late = listing("3" * 9, title="Late", end_min=50, created_min=-900)

    async def go():
        await seed(cog, watches=[make_watch()])
        cog.client = FakeClient(newest=[listing(title="Fresh", end_min=9000)], ending=[late], items={late.id: late})
        w = (await cog.store.read())["watches"][0]
        await cog._check_watch(w, NOW, 10)
        assert len(cog.sent) == 1 and cog.sent[0][1] == ["Fresh"]

        w = (await cog.store.read())["watches"][0]
        assert not Ebay._watch_due(w, TS + 60)
        at = NOW + timedelta(minutes=36)
        w["next_new"] = at.timestamp() + 600
        assert Ebay._watch_due(w, at.timestamp())
        await cog._check_watch(w, at, 10)
        assert cog.sent[1][1] == ["Late"] and "Ending soon" in cog.sent[1][0]
        w = (await cog.store.read())["watches"][0]
        assert not Ebay._watch_due(w, at.timestamp() + 60)
        await cog._check_watch({**w, "next_ending": 0}, at + timedelta(minutes=2), 10)
        assert len(cog.sent) == 2  # another sweep doesn't repeat it
    asyncio.run(go())


def test_ending_alert_skipped_when_outbid_past_max(cog):
    async def go():
        w = make_watch(next_new=TS + 999, next_ending=TS + 999, pending={"3" * 9: {"end": TS + 600, "sent": False}})
        await seed(cog, watches=[w])
        cog.client = FakeClient(items={"3" * 9: listing("3" * 9, price=140, end_min=10)})
        await cog._check_watch(w, NOW, 10)
        assert cog.sent == []
    asyncio.run(go())


def test_removed_watch_is_not_announced_or_restored(cog):
    async def go():
        await seed(cog)
        cog.client = FakeClient(newest=[listing()])
        await cog._check_watch(make_watch(ending_minutes=0), NOW, 10)
        assert cog.sent == [] and (await cog.store.read())["watches"] == []
    asyncio.run(go())


def test_track_price_ending_and_result(cog):
    async def step(item, now, expect):
        cog.client = FakeClient(items={"111111111": item} if item else {})
        await cog._check_track((await cog.store.read())["tracks"][0], now)
        assert expect in cog.sent[-1][0]

    async def go():
        await seed(cog, tracks=[make_track()])
        await step(listing(price=60, bids=2, end_min=120), NOW, "from $50.00 to **$60.00**")
        await step(listing(price=60, bids=2, end_min=120), NOW + timedelta(minutes=106), "ending soon")
        await step(listing(price=75, bids=5, end_min=120), NOW + timedelta(minutes=121), "Final bid: **$75.00** (5 bids)")
        assert len(cog.sent) == 3 and (await cog.store.read())["tracks"] == []
    asyncio.run(go())


def test_track_vanished_listing_uses_last_price(cog):
    async def go():
        await seed(cog, tracks=[make_track()])
        cog.client = FakeClient()
        await cog._check_track((await cog.store.read())["tracks"][0], NOW)
        assert "last price I saw" in cog.sent[0][0] and (await cog.store.read())["tracks"] == []
    asyncio.run(go())


def test_loop_backs_off_on_errors_and_rate_limit(cog, monkeypatch):
    monkeypatch.setattr(ebay, "configured", lambda: True)

    async def go():
        ts = datetime.now(timezone.utc).timestamp()
        await seed(cog, watches=[make_watch(next_new=0, next_ending=0)])
        cog.client = FakeClient(error=EbayError("down"))
        await Ebay.check_loop.coro(cog)
        await Ebay.check_loop.coro(cog)
        w = (await cog.store.read())["watches"][0]
        assert cog.client.calls == 1 and w["next_new"] >= ts + 299 and w["seen"] == {}

        await seed(cog, watches=[make_watch(next_new=0), make_watch(id=2, next_new=0)])
        cog.client = FakeClient(error=RateLimited("limit"))
        await Ebay.check_loop.coro(cog)
        assert cog.client.calls == 1 and cog.paused_until > ts + 3500
    asyncio.run(go())


# --- threads ---

class Http404:
    status, reason = 404, "Not Found"


class FakeThread:
    def __init__(self, id):
        self.id, self.sent, self.archived = id, [], False

    async def send(self, text, **k):
        self.sent.append(text)

    async def edit(self, archived):
        self.archived = archived


class FakeChannel(discord.TextChannel):
    __slots__ = ("sent", "threads_made", "refuse")

    def __init__(self, refuse=False):
        self.id, self.sent, self.threads_made, self.refuse = 2, [], [], refuse

    async def create_thread(self, **k):
        if self.refuse:
            raise discord.Forbidden(Http404, "no")
        t = FakeThread(100 + len(self.threads_made))
        self.threads_made.append((k["name"], t))
        return t

    def get_partial_message(self, message_id):
        return self

    async def send(self, text, **k):
        self.sent.append(text)


class FakeBot:
    def __init__(self, channel, archived=()):
        self.channel, self.archived = channel, {t.id: t for t in archived}

    def get_channel(self, id):
        return self.channel if id == 2 else next((t for _, t in self.channel.threads_made if t.id == id), None)

    async def fetch_channel(self, id):
        if id in self.archived:
            return self.archived[id]
        raise discord.NotFound(Http404, "gone")


def deliver(cog, bot, times=1, **kw):
    cog.bot = bot
    del cog._deliver  # use the real one

    async def go():
        await seed(cog, watches=[make_watch(**kw)])
        for _ in range(times):
            await cog._deliver("watches", (await cog.store.read())["watches"][0], "hello", [])
        return (await cog.store.read())["watches"][0]
    return asyncio.run(go())


def test_existing_alert_gets_one_thread_and_reuses_it(cog):
    ch = FakeChannel()
    w = deliver(cog, FakeBot(ch), times=2)  # saved before threads existed: no thread_id at all
    assert [n for n, _ in ch.threads_made] == ["🔎 x230"] and ch.sent == []
    assert w["thread_id"] == 100 and ch.threads_made[0][1].sent == ["<@7> hello"] * 2


def test_archived_thread_is_reused(cog):
    ch, old = FakeChannel(), FakeThread(55)
    deliver(cog, FakeBot(ch, archived=[old]), thread_id=55)
    assert old.sent == ["<@7> hello"] and ch.threads_made == []


def test_deleted_thread_is_replaced(cog):
    ch = FakeChannel()
    w = deliver(cog, FakeBot(ch), thread_id=55)
    assert w["thread_id"] == 100 and ch.threads_made[0][1].sent == ["<@7> hello"]


def test_falls_back_to_channel_without_thread_permission(cog):
    ch = FakeChannel(refuse=True)
    w = deliver(cog, FakeBot(ch))
    assert ch.sent == ["<@7> hello"] and not w.get("thread_id") and w["failures"] == 0


def test_save_keeps_thread_opened_during_a_check(cog):
    async def go():
        await seed(cog, watches=[make_watch(thread_id=9)])
        await Ebay._save("watches", make_watch())
        assert (await cog.store.read())["watches"][0]["thread_id"] == 9
    asyncio.run(go())


def test_new_alert_starts_thread_on_reply_and_close_archives(cog):
    ch = FakeChannel()
    cog.bot = FakeBot(ch)

    async def go():
        await seed(cog, tracks=[make_track(title="T" * 200)])
        await cog._start_thread("tracks", make_track(title="T" * 200), FakeThread(1))
        assert (await cog.store.read())["tracks"][0]["thread_id"] == 100
        await cog._close_thread(100)
        assert await cog._start_thread("tracks", make_track(dm=True)) is None
    asyncio.run(go())
    name, thread = ch.threads_made[0]
    assert len(name) == 100 and thread.sent[0].startswith("<@7>") and thread.archived
