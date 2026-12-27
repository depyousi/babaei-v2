"""Additive SQLite migration for explicit panel ownership.

Designed for the new release and tested against a synthetic legacy schema.
It is not run against the user's uploaded/live database.
"""
from __future__ import annotations
import sqlite3


def _columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {row[1] for row in conn.execute(f'PRAGMA table_info("{table}")')}


def apply(conn: sqlite3.Connection) -> None:
    conn.execute("PRAGMA foreign_keys=OFF")
    try:
        conn.execute("BEGIN IMMEDIATE")
        if "panel_key" not in _columns(conn, "orders"):
            conn.execute("ALTER TABLE orders ADD COLUMN panel_key TEXT NOT NULL DEFAULT 'default'")
        if "panel_key" not in _columns(conn, "pending_payments"):
            conn.execute("ALTER TABLE pending_payments ADD COLUMN panel_key TEXT NOT NULL DEFAULT 'default'")
        if "product_id" not in _columns(conn, "orders"):
            conn.execute("ALTER TABLE orders ADD COLUMN product_id INTEGER")

        # Rebuild free_trials so a customer may have one trial per panel.
        if "panel_key" not in _columns(conn, "free_trials"):
            conn.execute("""
                CREATE TABLE free_trials_v2 (
                    telegram_id INTEGER NOT NULL,
                    panel_key TEXT NOT NULL DEFAULT 'default',
                    client_email TEXT NOT NULL,
                    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (telegram_id, panel_key)
                )
            """)
            conn.execute("""
                INSERT INTO free_trials_v2(telegram_id, panel_key, client_email, created_at)
                SELECT telegram_id, 'default', client_email, created_at FROM free_trials
            """)
            conn.execute("DROP TABLE free_trials")
            conn.execute("ALTER TABLE free_trials_v2 RENAME TO free_trials")

        # Rebuild reminder key: same email may exist on multiple panels.
        reminder_cols = _columns(conn, "reminder_sent")
        pk_cols = [row[1] for row in sorted(
            (r for r in conn.execute('PRAGMA table_info("reminder_sent")') if r[5]),
            key=lambda r: r[5])]
        if "panel_key" not in reminder_cols or pk_cols != ["telegram_id", "panel_key", "client_email", "reason"]:
            conn.execute("""
                CREATE TABLE reminder_sent_v2 (
                    telegram_id INTEGER NOT NULL,
                    panel_key TEXT NOT NULL DEFAULT 'default',
                    client_email TEXT NOT NULL,
                    reason TEXT NOT NULL,
                    sent_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    PRIMARY KEY (telegram_id, panel_key, client_email, reason)
                )
            """)
            conn.execute("""
                INSERT OR IGNORE INTO reminder_sent_v2
                    (telegram_id, panel_key, client_email, reason, sent_at)
                SELECT telegram_id, 'default', client_email, reason, sent_at
                FROM reminder_sent
            """)
            conn.execute("DROP TABLE reminder_sent")
            conn.execute("ALTER TABLE reminder_sent_v2 RENAME TO reminder_sent")

        conn.execute("CREATE INDEX IF NOT EXISTS idx_orders_panel_client ON orders(panel_key, client_email, id)")
        conn.execute("""
            CREATE TABLE IF NOT EXISTS service_products (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                panel_key TEXT NOT NULL,
                traffic_gb REAL NOT NULL,
                duration_days INTEGER NOT NULL DEFAULT 30,
                price INTEGER NOT NULL DEFAULT 0,
                enabled INTEGER NOT NULL DEFAULT 1,
                settings_json TEXT NOT NULL DEFAULT '{}',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.execute("PRAGMA foreign_keys=ON")
