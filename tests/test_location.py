import asyncio
import base64
import json
import time

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

import cogs.location as location
from utils import storage

SECRET = "s3cret-value"


def basic(user, password):
    return "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode()


def run(tmp_path, monkeypatch, steps):
    monkeypatch.setattr(location, "SHARED_SECRET", SECRET)
    monkeypatch.setattr(storage, "LOCATION_PATH", tmp_path / "location.json")

    async def go():
        cog = location.Location(bot=None)
        app = web.Application()
        app.router.add_post("/location", cog._handle_location)
        async with TestClient(TestServer(app)) as client:
            return await steps(client)
    return asyncio.run(go())


def stored(tmp_path):
    return json.loads((tmp_path / "location.json").read_text())


def test_owntracks_location(tmp_path, monkeypatch):
    tst = int(time.time()) - 120

    async def steps(client):
        r = await client.post("/location", headers={"Authorization": basic("dynamicmeme", SECRET)},
                              json={"_type": "location", "lat": 40.7, "lon": -74.0, "acc": 12, "tst": tst, "batt": 80})
        assert r.status == 200 and await r.json() == []

    run(tmp_path, monkeypatch, steps)
    loc = stored(tmp_path)
    assert loc["lat"] == 40.7 and loc["lon"] == -74.0 and loc["accuracy"] == 12
    assert loc["received_at"].startswith(time.strftime("%Y-%m-%d", time.gmtime(tst)))


def test_owntracks_other_message_types_ignored(tmp_path, monkeypatch):
    async def steps(client):
        r = await client.post("/location", headers={"Authorization": basic("x", SECRET)},
                              json={"_type": "status", "android": {}})
        assert r.status == 200 and await r.json() == []

    run(tmp_path, monkeypatch, steps)
    assert not (tmp_path / "location.json").exists()


def test_older_backlog_point_does_not_overwrite(tmp_path, monkeypatch):
    now = int(time.time())

    async def steps(client):
        h = {"Authorization": basic("x", SECRET)}
        await client.post("/location", headers=h, json={"_type": "location", "lat": 1, "lon": 1, "tst": now - 60})
        await client.post("/location", headers=h, json={"_type": "location", "lat": 2, "lon": 2, "tst": now - 3600})

    run(tmp_path, monkeypatch, steps)
    assert stored(tmp_path)["lat"] == 1


def test_bearer_still_works(tmp_path, monkeypatch):
    async def steps(client):
        r = await client.post("/location", headers={"Authorization": f"Bearer {SECRET}"},
                              json={"lat": 10, "lon": 20, "accuracy": 5})
        assert r.status == 200 and await r.json() == {"status": "ok"}

    run(tmp_path, monkeypatch, steps)
    assert stored(tmp_path)["lat"] == 10


def test_wrong_password_rejected(tmp_path, monkeypatch):
    async def steps(client):
        for header in (basic("x", "nope"), "Bearer nope", "", "Basic !!!notbase64"):
            r = await client.post("/location", headers={"Authorization": header},
                                  json={"_type": "location", "lat": 1, "lon": 1})
            assert r.status == 401

    run(tmp_path, monkeypatch, steps)
    assert not (tmp_path / "location.json").exists()


def test_saved_fix_is_announced_to_other_features(tmp_path, monkeypatch):
    events = []

    class Bot:
        def dispatch(self, name, *args):
            events.append((name, args[:3]))

    monkeypatch.setattr(location, "SHARED_SECRET", SECRET)
    monkeypatch.setattr(storage, "LOCATION_PATH", tmp_path / "location.json")

    async def go():
        cog = location.Location(bot=Bot())
        app = web.Application()
        app.router.add_post("/location", cog._handle_location)
        async with TestClient(TestServer(app)) as client:
            h = {"Authorization": basic("x", SECRET)}
            now = int(time.time())
            await client.post("/location", headers=h, json={"_type": "location", "lat": 1, "lon": 2, "acc": 5, "tst": now})
            await client.post("/location", headers=h, json={"_type": "location", "lat": 3, "lon": 4, "tst": now - 999})
    asyncio.run(go())
    assert events == [("location_update", (1.0, 2.0, 5.0))]  # the older backlog point isn't
