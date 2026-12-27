from __future__ import annotations
import json
import aiosqlite
from aiogram.fsm.storage.base import BaseStorage, DefaultKeyBuilder, StorageKey, StateType


class SQLiteStorage(BaseStorage):
    """Small persistent aiogram FSM backend using the store's existing SQLite DB."""

    def __init__(self, db_path: str):
        self.db_path = db_path
        self.key_builder = DefaultKeyBuilder(
            with_bot_id=True,
            with_business_connection_id=True,
            with_destiny=True,
        )

    def _key(self, key: StorageKey) -> str:
        return self.key_builder.build(key)

    async def set_state(self, key: StorageKey, state: StateType = None) -> None:
        value = state.state if hasattr(state, "state") else state
        if value is not None:
            value = str(value)
        async with aiosqlite.connect(self.db_path, timeout=15) as db:
            await db.execute(
                "INSERT INTO fsm_storage(storage_key,state,data) VALUES(?,?, '{}') "
                "ON CONFLICT(storage_key) DO UPDATE SET state=excluded.state,updated_at=CURRENT_TIMESTAMP",
                (self._key(key), value),
            )
            await db.commit()

    async def get_state(self, key: StorageKey) -> str | None:
        async with aiosqlite.connect(self.db_path, timeout=15) as db:
            async with db.execute(
                "SELECT state FROM fsm_storage WHERE storage_key=? AND updated_at >= datetime('now','-14 days')",
                (self._key(key),)
            ) as cur:
                row = await cur.fetchone()
        return row[0] if row else None

    async def set_data(self, key: StorageKey, data: dict) -> None:
        encoded = json.dumps(data or {}, ensure_ascii=False, separators=(",", ":"))
        async with aiosqlite.connect(self.db_path, timeout=15) as db:
            await db.execute(
                "INSERT INTO fsm_storage(storage_key,state,data) VALUES(?,NULL,?) "
                "ON CONFLICT(storage_key) DO UPDATE SET data=excluded.data,updated_at=CURRENT_TIMESTAMP",
                (self._key(key), encoded),
            )
            await db.commit()

    async def get_data(self, key: StorageKey) -> dict:
        async with aiosqlite.connect(self.db_path, timeout=15) as db:
            async with db.execute(
                "SELECT data FROM fsm_storage WHERE storage_key=? AND updated_at >= datetime('now','-14 days')",
                (self._key(key),)
            ) as cur:
                row = await cur.fetchone()
        if not row:
            return {}
        try:
            value = json.loads(row[0])
            return value if isinstance(value, dict) else {}
        except (TypeError, ValueError):
            return {}

    async def cleanup_expired(self) -> None:
        async with aiosqlite.connect(self.db_path, timeout=15) as db:
            await db.execute("DELETE FROM fsm_storage WHERE updated_at < datetime('now','-30 days')")
            await db.commit()

    async def close(self) -> None:
        return None
