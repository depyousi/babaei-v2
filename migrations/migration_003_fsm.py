"""Persistent FSM state for safe bot restarts and release updates."""
from __future__ import annotations
import sqlite3


def apply(conn: sqlite3.Connection) -> None:
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS fsm_storage (
                storage_key TEXT PRIMARY KEY,
                state TEXT,
                data TEXT NOT NULL DEFAULT '{}',
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """)
        conn.execute("CREATE INDEX IF NOT EXISTS idx_fsm_updated ON fsm_storage(updated_at)")
        conn.commit()
    except Exception:
        conn.rollback()
        raise
