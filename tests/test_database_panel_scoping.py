import asyncio
import aiosqlite
import importlib
import os
import tempfile
import unittest
from unittest.mock import patch
from pathlib import Path


@unittest.skipUnless(importlib.util.find_spec("aiosqlite"), "aiosqlite is not installed in this build environment")
class DatabasePanelScopingTests(unittest.TestCase):
    def test_database_functions_preserve_panel_ownership(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.environ.setdefault("BOT_TOKEN", "test-token")
            os.environ.setdefault("SUPPORT", "@test_support")
            os.environ["DB_PATH"] = str(Path(tmp) / "test.sqlite3")
            import database
            database = importlib.reload(database)
            database.DB = os.environ["DB_PATH"]

            async def scenario():
                await database.init_db()
                await database.record_free_trial(99, "same", "nx")
                await database.record_free_trial(99, "same", "sx")
                self.assertTrue(await database.has_free_trial(99, "nx"))
                self.assertTrue(await database.has_free_trial(99, "sx"))
                await database.create_order(99, "same", 10, 100, "new", "nx")
                await database.create_order(99, "same", 20, 200, "new", "sx")
                rows = await database.get_user_orders(99)
                self.assertEqual({(r["panel_key"], r["client_email"]) for r in rows},
                                 {("nx", "same"), ("sx", "same")})
                await database.mark_reminder_sent(99, "same", "expiry", "nx")
                self.assertTrue(await database.has_reminder_sent(99, "same", "expiry", "nx"))
                self.assertFalse(await database.has_reminder_sent(99, "same", "expiry", "sx"))
                await database.add_balance(99, 500, "test wallet")
                self.assertTrue(await database.debit_balance(99, 100, "test debit"))
                self.assertFalse(await database.debit_balance(99, 500, "too much"))
                await database.create_pending_payment(99, 50, "file-id", "renew", "{}", "sx", wallet_used=200)
                payment = await database.get_pending_payment(1)
                self.assertEqual(payment["panel_key"], "sx")
                self.assertEqual(await database.get_balance(99), 200)
                self.assertTrue(await database.claim_pending_payment(1))
                self.assertFalse(await database.claim_pending_payment(1))
                store_ad_id = await database.create_store_ad(
                    "Store ad", "Local text", "https://store.example", "both"
                )
                async with aiosqlite.connect(database.DB) as ads_db:
                    await ads_db.execute(
                        "INSERT INTO global_ads_cache(remote_id,title,body,target_url,placement,enabled) VALUES(?,?,?,?,?,1)",
                        (7, "Owner ad", "Central text", "https://owner.example", "both"),
                    )
                    await ads_db.commit()
                with patch.dict(os.environ, {
                    "OWNER_CENTER_INSTALLATION_ROLE": "customer",
                    "OWNER_CENTER_ADS_ENABLED": "0",
                }):
                    ads = await database.get_active_ads("bot", limit=2)
                self.assertEqual([ad["source"] for ad in ads], ["store"])
                self.assertEqual([ad["title"] for ad in ads], ["Store ad"])
                with patch.dict(os.environ, {
                    "OWNER_CENTER_INSTALLATION_ROLE": "owner",
                    "OWNER_CENTER_ADS_ENABLED": "1",
                }):
                    owner_ads = await database.get_active_ads("bot", limit=2)
                self.assertEqual([ad["source"] for ad in owner_ads], ["owner", "store"])
                self.assertEqual([ad["title"] for ad in owner_ads], ["Owner ad", "Store ad"])
                await database.toggle_store_ad(store_ad_id)
                store_ads = await database.list_store_ads()
                self.assertEqual(store_ads[0]["enabled"], 0)
                await database.delete_store_ad(store_ad_id)

            asyncio.run(scenario())


if __name__ == "__main__":
    unittest.main()
