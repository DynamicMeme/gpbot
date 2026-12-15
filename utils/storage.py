"""JSON-backed storage for scheduled posts, audio schedules, and last known location.

Data shape (schedules.json):
{
  "<guild_id>": {
    "posts": [ {id, name, channel_id, message, frequency, day_of_week, time, last_run_date}, ... ],
    "audio": [ {id, name, file_path, frequency, day_of_week, time, last_run_date}, ... ]
  }
}

location.json is a single record: {lat, lon, accuracy, received_at}.

All reads/writes go through an asyncio.Lock so the scheduler loop and
slash-command handlers never race on the file.
"""
import asyncio
import json
from datetime import datetime, timezone
from pathlib import Path

DATA_PATH = Path(__file__).resolve().parent.parent / "data" / "schedules.json"
LOCATION_PATH = Path(__file__).resolve().parent.parent / "data" / "location.json"
_lock = asyncio.Lock()
_location_lock = asyncio.Lock()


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


async def update_item(guild_id: int, kind: str, item_id: str, changes: dict) -> tuple[dict | None, str | None]:
    """Apply changes to one item. Returns (updated item, None) or (None, error message).

    A "name" change is refused if another item of the same kind already uses that name.
    """
    async with _lock:
        data = _read()
        items = _guild_bucket(data, guild_id)[kind]
        item = next((i for i in items if i["id"] == item_id), None)
        if item is None:
            return None, "That schedule no longer exists."
        new_name = changes.get("name")
        if new_name and new_name != item["name"] and any(i["name"] == new_name for i in items):
            return None, f"Another schedule is already named `{new_name}`."
        item.update(changes)
        _write(data)
        return dict(item), None


async def mark_last_run(guild_id: int, kind: str, item_id: str, date_str: str) -> None:
    async with _lock:
        data = _read()
        bucket = _guild_bucket(data, guild_id)
        for item in bucket[kind]:
            if item["id"] == item_id:
                item["last_run_date"] = date_str
                break
        _write(data)


async def set_last_location(
    lat: float, lon: float, accuracy: float | None, reported_at: datetime | None = None
) -> bool:
    """Save the latest location. reported_at is when the phone took the fix (defaults to now).

    Returns False (and saves nothing) if a newer fix is already stored, which happens when the
    phone sends a backlog of queued points after being offline.
    """
    now = datetime.now(timezone.utc)
    when = min(reported_at or now, now)
    record = {"lat": lat, "lon": lon, "accuracy": accuracy, "received_at": when.isoformat()}
    async with _location_lock:
        if LOCATION_PATH.exists():
            content = LOCATION_PATH.read_text(encoding="utf-8").strip()
            if content:
                current = json.loads(content)
                if datetime.fromisoformat(current["received_at"]) > when:
                    return False
        LOCATION_PATH.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = LOCATION_PATH.with_suffix(".json.tmp")
        with tmp_path.open("w", encoding="utf-8") as f:
            json.dump(record, f, indent=2)
        tmp_path.replace(LOCATION_PATH)
        return True


async def get_last_location() -> dict | None:
    async with _location_lock:
        if not LOCATION_PATH.exists():
            return None
        with LOCATION_PATH.open("r", encoding="utf-8") as f:
            content = f.read().strip()
            return json.loads(content) if content else None
