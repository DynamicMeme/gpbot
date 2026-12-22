import asyncio
import json
import struct
from datetime import date

from cogs.birthdays import _next_occurrence, _occurs_on
from cogs.moderation import _pattern
from utils import gameserver


def test_birthdays():
    assert _occurs_on(12, 1, date(2026, 12, 1))
    assert _occurs_on(2, 29, date(2027, 2, 28))
    assert not _occurs_on(2, 29, date(2028, 2, 28))
    assert _occurs_on(2, 29, date(2028, 2, 29))
    assert _next_occurrence(1, 5, date(2026, 12, 1)) == date(2027, 1, 5)
    assert _next_occurrence(2, 29, date(2026, 12, 1)) == date(2027, 2, 28)


def test_filter_pattern():
    p = _pattern(["bad", "very bad thing"])
    assert p.search("that is BAD!")
    assert p.search("a very bad thing")
    assert not p.search("badminton")
    assert not p.search("sinbad")
    assert _pattern([]) is None


async def _fake_minecraft_server(reader, writer):
    await reader.read(1024)
    body = json.dumps({"version": {"name": "1.21.4"}, "players": {"online": 3, "max": 20},
                       "description": {"text": "§aHello", "extra": [{"text": " world"}]}}).encode()
    payload = gameserver._varint(0) + gameserver._varint(len(body)) + body
    writer.write(gameserver._varint(len(payload)) + payload)
    await writer.drain()
    writer.close()


def test_minecraft_ping():
    async def run():
        server = await asyncio.start_server(_fake_minecraft_server, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        async with server:
            st = await gameserver.check("minecraft", "127.0.0.1", port)
        return st
    st = asyncio.run(run())
    assert st.online and st.players == 3 and st.max_players == 20
    assert st.name == "Hello world" and st.detail == "1.21.4"


class _FakeA2S(asyncio.DatagramProtocol):
    def connection_made(self, transport):
        self.transport = transport

    def datagram_received(self, data, addr):
        if not data.endswith(b"\x01\x02\x03\x04"):
            self.transport.sendto(b"\xFF\xFF\xFF\xFF\x41\x01\x02\x03\x04", addr)
            return
        body = (b"\xFF\xFF\xFF\xFF\x49\x11" + b"My Valheim\x00" + b"Dungeon\x00" + b"valheim\x00" + b"Valheim\x00"
                + struct.pack("<H", 0) + bytes([4, 10, 0]))
        self.transport.sendto(body, addr)


def test_source_query_with_challenge():
    async def run():
        loop = asyncio.get_running_loop()
        transport, _ = await loop.create_datagram_endpoint(_FakeA2S, local_addr=("127.0.0.1", 0))
        port = transport.get_extra_info("sockname")[1]
        try:
            return await gameserver.check("source", "127.0.0.1", port)
        finally:
            transport.close()
    st = asyncio.run(run())
    assert st.online and st.players == 4 and st.max_players == 10
    assert st.name == "My Valheim" and "Valheim" in st.detail


def test_offline():
    st = asyncio.run(gameserver.check("tcp", "127.0.0.1", 1))
    assert not st.online and st.error


def test_birthday_target_permissions():
    from types import SimpleNamespace as NS
    from cogs.birthdays import Birthdays
    me, friend, botuser = NS(id=1, bot=False), NS(id=2, bot=False), NS(id=3, bot=True)
    cog = Birthdays.__new__(Birthdays)

    def inter(admin):
        return NS(user=me, permissions=NS(manage_guild=admin))
    assert cog._target(inter(False), None) == (me, None)
    assert cog._target(inter(False), me) == (me, None)
    assert cog._target(inter(False), friend)[1].startswith("You need")
    assert cog._target(inter(True), friend) == (friend, None)
    assert cog._target(inter(True), botuser)[0] is None


def test_birthday_shoutouts():
    from cogs.birthdays import shoutout, shoutouts
    assert shoutout([1]) == "🎉🎂 Happy birthday <@1>! 🎂🎉"
    assert shoutout([1], "Happy birthday {user}, old man!") == "Happy birthday <@1>, old man!"
    assert shoutout([1], "Have a good one!") == "<@1> Have a good one!"
    users = {"1": {"month": 1, "day": 1}, "2": {"month": 1, "day": 1, "message": "Yo {user}"},
             "3": {"month": 1, "day": 1}}
    assert shoutouts(users, ["1", "2", "3"]) == ["🎉🎂 Happy birthday <@1>, <@3>! 🎂🎉", "Yo <@2>"]
    assert shoutouts(users, ["2"]) == ["Yo <@2>"]
