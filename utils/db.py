"""Small JSON-file stores for feature data (one file per feature under data/).

Each store keeps its data in memory after the first read and writes the whole
file atomically on every edit. All access goes through a per-store asyncio.Lock
so background loops and slash commands never race.

    data = await store("reminders").read()          # deep copy, safe to mutate
    async with store("reminders").edit() as data:   # mutate in place, saved on exit
        data.setdefault("items", []).append(...)
"""
import asyncio
import copy
import json
from contextlib import asynccontextmanager
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parent.parent / "data"

_stores: dict[str, "JsonStore"] = {}


class JsonStore:
    def __init__(self, name: str):
        self.path = DATA_DIR / f"{name}.json"
        self._lock = asyncio.Lock()
        self._data: dict | None = None

    def _load(self) -> dict:
        if self._data is None:
            if self.path.exists():
                content = self.path.read_text(encoding="utf-8").strip()
                self._data = json.loads(content) if content else {}
            else:
                self._data = {}
        return self._data

    def _write(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(self._data, indent=2), encoding="utf-8")
        tmp.replace(self.path)

    async def read(self) -> dict:
        async with self._lock:
            return copy.deepcopy(self._load())

    @asynccontextmanager
    async def edit(self):
        async with self._lock:
            data = self._load()
            backup = copy.deepcopy(data)
            try:
                yield data
            except BaseException:
                # Roll back in-memory changes if the edit block failed.
                self._data = backup
                raise
            self._write()


def store(name: str) -> JsonStore:
    if name not in _stores:
        _stores[name] = JsonStore(name)
    return _stores[name]


def guild_bucket(data: dict, guild_id: int, default_factory=dict):
    """Return (creating if needed) the per-guild section of a store's data."""
    return data.setdefault(str(guild_id), default_factory())
