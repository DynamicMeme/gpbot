"""Per-server settings (time zone, feature channels, etc.) stored in data/settings.json."""
import os
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from utils.db import store, guild_bucket

_settings = store("settings")


def default_timezone_name() -> str:
    """The container's TZ env var if it is a valid zone, otherwise UTC."""
    name = os.getenv("TZ", "").strip()
    if name:
        try:
            ZoneInfo(name)
            return name
        except (ZoneInfoNotFoundError, ValueError):
            pass
    return "UTC"


async def get(guild_id: int, key: str, default=None):
    data = await _settings.read()
    return data.get(str(guild_id), {}).get(key, default)


async def set(guild_id: int, key: str, value) -> None:  # noqa: A001 - module-level API
    async with _settings.edit() as data:
        bucket = guild_bucket(data, guild_id)
        if value is None:
            bucket.pop(key, None)
        else:
            bucket[key] = value


async def all_for(guild_id: int) -> dict:
    data = await _settings.read()
    return data.get(str(guild_id), {})


async def timezone_name(guild_id: int | None) -> str:
    if guild_id is None:
        return default_timezone_name()
    return await get(guild_id, "timezone") or default_timezone_name()


async def timezone(guild_id: int | None) -> ZoneInfo:
    return ZoneInfo(await timezone_name(guild_id))
