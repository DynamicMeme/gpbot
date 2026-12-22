import asyncio
import io

import pytest
from PIL import Image

import cogs.flyers as flyers_mod
from cogs.flyers import Flyers, compress_image, find_scraper, header_for, image_name
from flyers import SCRAPERS, FlyerResult, FlyerScraper
from utils.db import JsonStore


def test_all_stores_registered():
    keys = {cls.store_key for cls in SCRAPERS}
    assert keys == {"sloan", "niagara_produce", "market_in_the_square", "mighty_taco", "tops", "dashs", "aldi"}
    assert find_scraper("sloan").store_name
    assert find_scraper("nope") is None


def test_image_name():
    assert image_name("https://x/a/page_1.PNG?v=2", 3) == "flyer_3.png"
    assert image_name("https://x/a/flyer", 1) == "flyer_1.jpg"


def test_header():
    r = FlyerResult("Sloan's", "sloan", "https://s", ["a"], date_range="Dec 18 - Dec 24")
    assert header_for(r, None) == "**Sloan's** — new weekly flyer (Dec 18 - Dec 24)"
    assert header_for(r, 5).startswith("<@&5> ")


def test_compress_image_shrinks_under_limit(monkeypatch):
    monkeypatch.setattr(flyers_mod, "MAX_FILE_BYTES", 50_000)
    img = Image.effect_noise((600, 600), 100).convert("RGBA")
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    out = compress_image(buf.getvalue())
    assert out[:2] == b"\xff\xd8"  # JPEG


def make_scraper(urls):
    class S(FlyerScraper):
        store_name, store_key = "Test Store", "test"

        async def fetch(self):
            return FlyerResult(self.store_name, self.store_key, "https://t", list(urls)) if urls else None
    return S


def test_check_store_posts_only_when_changed(tmp_path, monkeypatch):
    st = JsonStore("flyers")
    st.path = tmp_path / "flyers.json"
    monkeypatch.setattr(flyers_mod, "_flyers", st)
    cog = Flyers.__new__(Flyers)
    cog.lock = asyncio.Lock()
    cog.channel = lambda data: object() if data.get("channel_id") == 1 else None
    posted = []

    async def fake_post(channel, result, role):
        posted.append(result.content_hash)
        return 1
    cog.post = fake_post

    async def run():
        assert await cog.check_store(make_scraper(["a"])) == "no flyer channel set"
        async with st.edit() as d:
            d["channel_id"] = 1
        assert await cog.check_store(make_scraper(["a"])) == "posted"
        assert await cog.check_store(make_scraper(["a"])) == "no change"
        assert await cog.check_store(make_scraper(["a"]), force=True) == "posted"
        assert await cog.check_store(make_scraper(["a", "b"])) == "posted"
        assert await cog.check_store(make_scraper([])) == "no flyer found"
        return await st.read()

    data = asyncio.run(run())
    assert len(posted) == 3
    s = data["stores"]["test"]
    assert s["hash"] == posted[-1] and s["last_error"] == "No flyer found" and s["last_checked"]


def test_hash_matches_flyerbot():
    # Hashes migrated from FlyerBot's state.json must keep matching, or every flyer reposts.
    import hashlib
    r = FlyerResult("X", "x", "u", ["https://a/1.jpg", "https://a/2.jpg"])
    assert r.content_hash == hashlib.sha256(b"https://a/1.jpg|https://a/2.jpg").hexdigest()
