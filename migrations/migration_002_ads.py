"""Local-store ads and cached Owner Center ads."""
from __future__ import annotations
import sqlite3


def apply(conn: sqlite3.Connection) -> None:
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS store_ads (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                body TEXT NOT NULL,
                target_url TEXT NOT NULL,
                placement TEXT NOT NULL DEFAULT 'both',
                enabled INTEGER NOT NULL DEFAULT 1,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS global_ads_cache (
                remote_id INTEGER PRIMARY KEY,
                title TEXT NOT NULL,
                body TEXT NOT NULL,
                target_url TEXT NOT NULL,
                placement TEXT NOT NULL DEFAULT 'both',
                enabled INTEGER NOT NULL DEFAULT 1,
                synced_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_store_ads_enabled ON store_ads(enabled, placement)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_global_ads_enabled ON global_ads_cache(enabled, placement)")
        conn.commit()
    except Exception:
        conn.rollback()
        raise
