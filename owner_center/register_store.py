#!/usr/bin/env python3
"""Register a store and print its one-time bearer token."""
from __future__ import annotations
import argparse
import hashlib
import secrets
import sqlite3
from pathlib import Path
import os


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", default=os.getenv("OWNER_CENTER_DB_PATH", "/var/lib/babaei-owner/owner.sqlite3"))
    parser.add_argument("--key", required=True, help="Stable non-personal store key")
    parser.add_argument("--name", required=True, help="Display name for this installation")
    args = parser.parse_args()
    if not args.key.replace("-", "").replace("_", "").isalnum() or len(args.key) > 40:
        raise SystemExit("Store key may contain only letters, digits, hyphens and underscores")
    path = Path(args.db).resolve()
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    token = secrets.token_urlsafe(48)
    token_hash = hashlib.sha256(token.encode()).hexdigest()
    conn = sqlite3.connect(path, timeout=15)
    try:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS stores (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                store_key TEXT NOT NULL UNIQUE,
                display_name TEXT NOT NULL,
                token_hash TEXT NOT NULL UNIQUE,
                enabled INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
                last_seen_at TEXT
            )
        """)
        conn.execute("INSERT INTO stores(store_key,display_name,token_hash) VALUES(?,?,?)",
                     (args.key, args.name, token_hash))
        conn.commit()
    finally:
        conn.close()
    os.chmod(path, 0o600)
    print("Store registered. Copy this token into the store's private environment file now:")
    print(token)
    print("It is stored as a hash centrally and cannot be displayed again.")


if __name__ == "__main__":
    main()
