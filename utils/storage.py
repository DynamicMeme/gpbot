"""JSON-backed storage for scheduled posts and audio schedules.

Data shape:
{
  "<guild_id>": {
    "posts": [ {id, name, channel_id, message, frequency, day_of_week, time, last_run_date}, ... ],
    "audio": [ {id, name, file_path, frequency, day_of_week, time, last_run_date}, ... ]
  }
}

All reads/writes go through a single asyncio.Lock so the scheduler loop and
slash-command handlers never race on the file.
"""
import asyncio
import json
from pathlib import Path

DATA_PATH = Path(__file__).resolve().parent.parent / "data" / "schedules.json"
_lock = asyncio.Lock()


def _read() -> dict:
    if not DATA_PATH.exists():
        return {}
    with DATA_PATH.open("r", encoding="utf-8") as f:
        content = f.read().strip()
        return json.loads(content) if content else {}


def _write(data: dict) -> None:
    DATA_PATH.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = DATA_PATH.with_suffix(".json.tmp")
    with tmp_path.open("w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    tmp_path.replace(DATA_PATH)


async def load_all() -> dict:
    async with _lock:
        return _read()


def _guild_bucket(data: dict, guild_id: int) -> dict:
    key = str(guild_id)
    if key not in data:
        data[key] = {"posts": [], "audio": []}
    return data[key]


async def list_items(guild_id: int, kind: str) -> list:
    async with _lock:
        data = _read()
        return list(_guild_bucket(data, guild_id).get(kind, []))


async def add_item(guild_id: int, kind: str, item: dict) -> None:
    async with _lock:
        data = _read()
        bucket = _guild_bucket(data, guild_id)
        bucket[kind].append(item)
        _write(data)


async def remove_item(guild_id: int, kind: str, name: str) -> bool:
    async with _lock:
        data = _read()
        bucket = _guild_bucket(data, guild_id)
        before = len(bucket[kind])
        bucket[kind] = [i for i in bucket[kind] if i["name"] != name]
        removed = len(bucket[kind]) != before
        if removed:
            _write(data)
        return removed


async def name_exists(guild_id: int, kind: str, name: str) -> bool:
    async with _lock:
        data = _read()
        bucket = _guild_bucket(data, guild_id)
        return any(i["name"] == name for i in bucket[kind])


async def mark_last_run(guild_id: int, kind: str, item_id: str, date_str: str) -> None:
    async with _lock:
        data = _read()
        bucket = _guild_bucket(data, guild_id)
        for item in bucket[kind]:
            if item["id"] == item_id:
                item["last_run_date"] = date_str
                break
        _write(data)
