"""Game server status checks: Minecraft (Java server list ping), Source/A2S (Valheim, CS2, Rust,
ARK, etc.) and a plain TCP port check for everything else."""
import asyncio
import json
import re
import struct
import time
from dataclasses import dataclass


@dataclass
class ServerStatus:
    online: bool
    players: int | None = None
    max_players: int | None = None
    name: str | None = None
    detail: str | None = None
    latency_ms: int | None = None
    error: str | None = None


def _varint(n: int) -> bytes:
    out = b""
    n &= 0xFFFFFFFF
    while True:
        b = n & 0x7F
        n >>= 7
        out += bytes([b | (0x80 if n else 0)])
        if not n:
            return out


async def _read_varint(reader: asyncio.StreamReader) -> int:
    result = 0
    for i in range(5):
        b = (await reader.readexactly(1))[0]
        result |= (b & 0x7F) << (7 * i)
        if not b & 0x80:
            return result
    raise ValueError("VarInt too long")


def _motd_text(desc) -> str:
    if isinstance(desc, str):
        text = desc
    elif isinstance(desc, dict):
        text = desc.get("text", "") + "".join(_motd_text(x) for x in desc.get("extra", []))
    elif isinstance(desc, list):
        text = "".join(_motd_text(x) for x in desc)
    else:
        text = ""
    return re.sub(r"§.", "", text)


async def check_minecraft(host: str, port: int, timeout: float = 5) -> ServerStatus:
    start = time.monotonic()
    reader, writer = await asyncio.wait_for(asyncio.open_connection(host, port), timeout)
    try:
        host_b = host.encode()
        handshake = _varint(0) + _varint(767) + _varint(len(host_b)) + host_b + struct.pack(">H", port) + _varint(1)
        writer.write(_varint(len(handshake)) + handshake + _varint(1) + b"\x00")
        await writer.drain()

        async def read_response():
            await _read_varint(reader)  # packet length
            if await _read_varint(reader) != 0:
                raise ValueError("unexpected packet")
            length = await _read_varint(reader)
            return json.loads(await reader.readexactly(length))

        data = await asyncio.wait_for(read_response(), timeout)
    finally:
        writer.close()
    players = data.get("players", {})
    return ServerStatus(
        online=True,
        players=players.get("online"),
        max_players=players.get("max"),
        name=_motd_text(data.get("description"))[:100] or None,
        detail=data.get("version", {}).get("name"),
        latency_ms=int((time.monotonic() - start) * 1000),
    )


class _UDPQuery(asyncio.DatagramProtocol):
    def __init__(self):
        self.queue: asyncio.Queue[bytes] = asyncio.Queue()

    def datagram_received(self, data, addr):
        self.queue.put_nowait(data)


def _cstring(data: bytes, pos: int) -> tuple[str, int]:
    end = data.index(b"\x00", pos)
    return data[pos:end].decode("utf-8", "replace"), end + 1


async def check_source(host: str, port: int, timeout: float = 5) -> ServerStatus:
    loop = asyncio.get_running_loop()
    start = time.monotonic()
    transport, proto = await loop.create_datagram_endpoint(_UDPQuery, remote_addr=(host, port))
    try:
        request = b"\xFF\xFF\xFF\xFFTSource Engine Query\x00"
        transport.sendto(request)
        data = await asyncio.wait_for(proto.queue.get(), timeout)
        if data[4:5] == b"\x41":  # challenge: resend with the 4-byte challenge appended
            transport.sendto(request + data[5:9])
            data = await asyncio.wait_for(proto.queue.get(), timeout)
    finally:
        transport.close()
    if data[4:5] != b"\x49":
        raise ValueError("unexpected A2S response")
    pos = 6  # header (4) + type (1) + protocol (1)
    name, pos = _cstring(data, pos)
    map_name, pos = _cstring(data, pos)
    _folder, pos = _cstring(data, pos)
    game, pos = _cstring(data, pos)
    pos += 2  # app id
    players, max_players = data[pos], data[pos + 1]
    return ServerStatus(
        online=True, players=players, max_players=max_players, name=name[:100],
        detail=" · ".join(x for x in (game, map_name) if x)[:100],
        latency_ms=int((time.monotonic() - start) * 1000),
    )


async def check_tcp(host: str, port: int, timeout: float = 5) -> ServerStatus:
    start = time.monotonic()
    _reader, writer = await asyncio.wait_for(asyncio.open_connection(host, port), timeout)
    writer.close()
    return ServerStatus(online=True, latency_ms=int((time.monotonic() - start) * 1000))


CHECKERS = {"minecraft": check_minecraft, "source": check_source, "tcp": check_tcp}


async def check(kind: str, host: str, port: int) -> ServerStatus:
    try:
        return await CHECKERS[kind](host, port)
    except asyncio.TimeoutError:
        return ServerStatus(online=False, error="timed out")
    except (OSError, ValueError, IndexError, json.JSONDecodeError, asyncio.IncompleteReadError) as e:
        return ServerStatus(online=False, error=type(e).__name__ if not str(e) else str(e)[:100])
