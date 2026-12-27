import importlib.util
import sqlite3
import unittest
from pathlib import Path

MIGRATIONS = Path(__file__).parents[1] / "migrations"
MODULE_PATH = MIGRATIONS / "migration_001_multi_panel.py"
spec = importlib.util.spec_from_file_location("multi_panel_migration", MODULE_PATH)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
ADS_PATH = MIGRATIONS / "migration_002_ads.py"
ads_spec = importlib.util.spec_from_file_location("ads_migration", ADS_PATH)
ads_module = importlib.util.module_from_spec(ads_spec)
ads_spec.loader.exec_module(ads_module)
FSM_PATH = MIGRATIONS / "migration_003_fsm.py"
fsm_spec = importlib.util.spec_from_file_location("fsm_migration", FSM_PATH)
fsm_module = importlib.util.module_from_spec(fsm_spec)
fsm_spec.loader.exec_module(fsm_module)


class MigrationTests(unittest.TestCase):
    def make_legacy_db(self):
        conn = sqlite3.connect(":memory:")
        conn.executescript("""
            CREATE TABLE orders(id INTEGER PRIMARY KEY, telegram_id INTEGER NOT NULL,
                client_email TEXT NOT NULL, gb INTEGER NOT NULL, amount_paid INTEGER NOT NULL,
                order_type TEXT NOT NULL DEFAULT 'new', created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP);
            CREATE TABLE pending_payments(id INTEGER PRIMARY KEY, telegram_id INTEGER NOT NULL,
                amount INTEGER NOT NULL, receipt_file_id TEXT, purpose TEXT, meta TEXT,
                status TEXT NOT NULL DEFAULT 'pending', created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                reviewed_at TIMESTAMP);
            CREATE TABLE free_trials(telegram_id INTEGER PRIMARY KEY, client_email TEXT NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP);
            CREATE TABLE reminder_sent(telegram_id INTEGER NOT NULL, client_email TEXT NOT NULL,
                reason TEXT NOT NULL, sent_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY(telegram_id, client_email, reason));
            INSERT INTO orders(telegram_id,client_email,gb,amount_paid) VALUES(5,'legacy-user',10,100);
            INSERT INTO pending_payments(telegram_id,amount,purpose) VALUES(5,100,'purchase');
            INSERT INTO free_trials(telegram_id,client_email) VALUES(5,'trial-user');
            INSERT INTO reminder_sent(telegram_id,client_email,reason) VALUES(5,'legacy-user','expiry');
        """)
        return conn

    def test_migration_preserves_legacy_rows_and_adds_panel_keys(self):
        conn = self.make_legacy_db()
        self.addCleanup(conn.close)
        module.apply(conn)
        self.assertEqual(conn.execute("SELECT panel_key FROM orders").fetchone()[0], "default")
        self.assertEqual(conn.execute("SELECT panel_key FROM pending_payments").fetchone()[0], "default")
        self.assertIsNone(conn.execute("SELECT product_id FROM orders").fetchone()[0])
        self.assertIsNotNone(conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='service_products'").fetchone())
        self.assertEqual(conn.execute("SELECT panel_key,client_email FROM free_trials").fetchone(),
                         ("default", "trial-user"))
        self.assertEqual(conn.execute("SELECT panel_key,client_email,reason FROM reminder_sent").fetchone(),
                         ("default", "legacy-user", "expiry"))

    def test_migration_is_idempotent(self):
        conn = self.make_legacy_db()
        self.addCleanup(conn.close)
        module.apply(conn)
        module.apply(conn)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0], 1)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM free_trials").fetchone()[0], 1)

    def test_ads_migration_creates_separate_store_and_owner_cache(self):
        conn = self.make_legacy_db()
        self.addCleanup(conn.close)
        module.apply(conn)
        ads_module.apply(conn)
        ads_module.apply(conn)
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        self.assertIn("store_ads", tables)
        self.assertIn("global_ads_cache", tables)

    def test_fsm_migration_creates_persistent_state_table(self):
        conn = self.make_legacy_db()
        self.addCleanup(conn.close)
        module.apply(conn)
        ads_module.apply(conn)
        fsm_module.apply(conn)
        fsm_module.apply(conn)
        columns = {row[1] for row in conn.execute("PRAGMA table_info(fsm_storage)")}
        self.assertEqual(columns, {"storage_key", "state", "data", "updated_at"})

    def test_reminders_are_scoped_by_panel(self):
        conn = self.make_legacy_db()
        self.addCleanup(conn.close)
        module.apply(conn)
        conn.execute("INSERT INTO reminder_sent(telegram_id,panel_key,client_email,reason) VALUES(5,'nx','same','expiry')")
        conn.execute("INSERT INTO reminder_sent(telegram_id,panel_key,client_email,reason) VALUES(5,'sanaei','same','expiry')")
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM reminder_sent WHERE client_email='same'").fetchone()[0], 2)


if __name__ == "__main__":
    unittest.main()
