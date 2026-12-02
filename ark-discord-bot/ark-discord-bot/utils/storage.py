"""Persistencia simple en JSON (canales creados por el setup y solicitudes)."""
import asyncio
import json
from pathlib import Path
from typing import Any

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
DATA_DIR.mkdir(exist_ok=True)


class JsonStore:
    def __init__(self, filename: str):
        self.path = DATA_DIR / filename
        self._lock = asyncio.Lock()
        self.data: dict[str, Any] = {}
        if self.path.exists():
            try:
                self.data = json.loads(self.path.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                self.data = {}

    def get(self, key: str, default: Any = None) -> Any:
        return self.data.get(key, default)

    async def set(self, key: str, value: Any) -> None:
        async with self._lock:
            self.data[key] = value
            self._flush()

    async def delete(self, key: str) -> None:
        async with self._lock:
            self.data.pop(key, None)
            self._flush()

    def _flush(self) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, indent=2, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.path)


# guild_id -> {"category": id, "apply_channel": id, "log_channel": id, ...}
guild_config = JsonStore("guild_config.json")
# f"{guild_id}:{user_id}" -> {"status": ..., "channel_id": ..., "answers": {...}, "updated": ts}
applications = JsonStore("applications.json")
