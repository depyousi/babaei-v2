import asyncio
import sqlite3
import tempfile
import unittest
from pathlib import Path

try:
    from aiogram.fsm.storage.base import StorageKey
    from utils.fsm_storage import SQLiteStorage
except ImportError as exc:
    raise unittest.SkipTest(f"aiogram is not installed in this build environment: {exc}")


class SQLiteFSMStorageTests(unittest.TestCase):
    def test_state_and_data_survive_storage_recreation(self):
        async def run(path):
            conn = sqlite3.connect(path)
            try:
                conn.execute("CREATE TABLE fsm_storage(storage_key TEXT PRIMARY KEY,state TEXT,data TEXT NOT NULL DEFAULT '{}',updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)")
                conn.commit()
            finally:
                conn.close()
            key = StorageKey(bot_id=10, chat_id=20, user_id=30)
            first = SQLiteStorage(str(path))
            await first.set_state(key, "PurchaseSt:gb")
            await first.set_data(key, {"gb": 20, "panel_key": "nexora"})
            await first.close()
            second = SQLiteStorage(str(path))
            self.assertEqual(await second.get_state(key), "PurchaseSt:gb")
            self.assertEqual(await second.get_data(key), {"gb": 20, "panel_key": "nexora"})
            await second.set_state(key, None)
            self.assertIsNone(await second.get_state(key))
            await second.close()

        with tempfile.TemporaryDirectory() as tmp:
            asyncio.run(run(Path(tmp) / "fsm.sqlite3"))


if __name__ == "__main__":
    unittest.main()
