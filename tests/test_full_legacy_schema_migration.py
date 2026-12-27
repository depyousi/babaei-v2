"""Regression test using the complete legacy SQLite schema (synthetic data only)."""
import importlib.util
import sqlite3
import unittest
from pathlib import Path

ROOT = Path(__file__).parents[1]
MIGRATIONS = ROOT / "migrations"


def load_migration(filename, module_name):
    spec = importlib.util.spec_from_file_location(module_name, MIGRATIONS / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


multi = load_migration("migration_001_multi_panel.py", "legacy_schema_multi")
ads = load_migration("migration_002_ads.py", "legacy_schema_ads")
fsm = load_migration("migration_003_fsm.py", "legacy_schema_fsm")


class FullLegacySchemaMigrationTests(unittest.TestCase):
    def test_all_legacy_tables_and_rows_survive_all_migrations(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.executescript("""
            CREATE TABLE bot_settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE broadcast_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT, message TEXT,
                sent_count INTEGER DEFAULT 0, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE discount_codes (
                id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT NOT NULL UNIQUE,
                percent INTEGER NOT NULL, max_uses INTEGER NOT NULL DEFAULT 1,
                used_count INTEGER NOT NULL DEFAULT 0, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE discount_uses (
                id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT NOT NULL,
                telegram_id INTEGER NOT NULL, used_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(code, telegram_id)
            );
            CREATE TABLE free_trials (
                telegram_id INTEGER PRIMARY KEY, client_email TEXT NOT NULL,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE orders (
                id INTEGER PRIMARY KEY AUTOINCREMENT, telegram_id INTEGER NOT NULL,
                client_email TEXT NOT NULL, gb INTEGER NOT NULL, amount_paid INTEGER NOT NULL,
                order_type TEXT NOT NULL DEFAULT 'new', created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE pending_payments (
                id INTEGER PRIMARY KEY AUTOINCREMENT, telegram_id INTEGER NOT NULL,
                amount INTEGER NOT NULL, receipt_file_id TEXT, purpose TEXT, meta TEXT,
                status TEXT NOT NULL DEFAULT 'pending', created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                reviewed_at TIMESTAMP
            );
            CREATE TABLE referrals (
                inviter_id INTEGER NOT NULL, invitee_id INTEGER NOT NULL PRIMARY KEY,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE reminder_sent (
                telegram_id INTEGER NOT NULL, client_email TEXT NOT NULL, reason TEXT NOT NULL,
                sent_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                PRIMARY KEY (telegram_id, client_email, reason)
            );
            CREATE TABLE transactions (
                id INTEGER PRIMARY KEY AUTOINCREMENT, telegram_id INTEGER NOT NULL,
                amount INTEGER NOT NULL, description TEXT, created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE users (
                telegram_id INTEGER PRIMARY KEY, username TEXT, full_name TEXT,
                joined_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE wallets (
                telegram_id INTEGER PRIMARY KEY, balance INTEGER NOT NULL DEFAULT 0
            );

            INSERT INTO bot_settings(key,value) VALUES('welcome','hello');
            INSERT INTO broadcast_log(message,sent_count) VALUES('test broadcast',1);
            INSERT INTO discount_codes(code,percent,max_uses,used_count) VALUES('TEST10',10,5,1);
            INSERT INTO discount_uses(code,telegram_id) VALUES('TEST10',101);
            INSERT INTO free_trials(telegram_id,client_email) VALUES(101,'legacy-client');
            INSERT INTO orders(telegram_id,client_email,gb,amount_paid) VALUES(101,'legacy-client',10,100);
            INSERT INTO pending_payments(telegram_id,amount,purpose,meta) VALUES(101,100,'purchase','{}');
            INSERT INTO referrals(inviter_id,invitee_id) VALUES(100,101);
            INSERT INTO reminder_sent(telegram_id,client_email,reason) VALUES(101,'legacy-client','expiry');
            INSERT INTO transactions(telegram_id,amount,description) VALUES(101,100,'top up');
            INSERT INTO users(telegram_id,username,full_name) VALUES(101,'legacy_user','Legacy User');
            INSERT INTO wallets(telegram_id,balance) VALUES(101,500);
        """)

        legacy_tables = {
            row[0] for row in db.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            )
        }
        before = {}
        for table in sorted(legacy_tables):
            columns = [row[1] for row in db.execute(f'PRAGMA table_info("{table}")')]
            before[table] = (columns, db.execute(f'SELECT * FROM "{table}" ORDER BY rowid').fetchall())

        multi.apply(db)
        ads.apply(db)
        fsm.apply(db)
        # Repeated execution must remain safe for a database that has already migrated.
        multi.apply(db)
        ads.apply(db)
        fsm.apply(db)

        for table, (old_columns, old_rows) in before.items():
            new_columns = [row[1] for row in db.execute(f'PRAGMA table_info("{table}")')]
            self.assertTrue(set(old_columns).issubset(new_columns), table)
            select = ",".join(f'"{column}"' for column in old_columns)
            new_rows = db.execute(f'SELECT {select} FROM "{table}" ORDER BY rowid').fetchall()
            self.assertEqual(new_rows, old_rows, table)

        self.assertEqual(db.execute("SELECT panel_key FROM orders").fetchone()[0], "default")
        self.assertEqual(db.execute("SELECT panel_key FROM pending_payments").fetchone()[0], "default")
        self.assertEqual(db.execute("SELECT panel_key FROM free_trials").fetchone()[0], "default")
        self.assertEqual(db.execute("SELECT panel_key FROM reminder_sent").fetchone()[0], "default")
        for table in ("service_products", "store_ads", "global_ads_cache", "fsm_storage"):
            self.assertIsNotNone(db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)
            ).fetchone())
        self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0], "ok")
        self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])


if __name__ == "__main__":
    unittest.main()
