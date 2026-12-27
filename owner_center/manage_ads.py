#!/usr/bin/env python3
"""Manage global owner advertisements locally on the Owner Center host."""
from __future__ import annotations
import argparse
import sqlite3
import os
from pathlib import Path
from urllib.parse import urlparse

DEFAULT_DB = os.getenv("OWNER_CENTER_DB_PATH", "/var/lib/babaei-owner/owner.sqlite3")


def connect(path: str):
    db_path = Path(path).resolve()
    db_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    conn = sqlite3.connect(db_path, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("""
        CREATE TABLE IF NOT EXISTS global_ads (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            body TEXT NOT NULL,
            target_url TEXT NOT NULL,
            placement TEXT NOT NULL DEFAULT 'both',
            enabled INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
    """)
    return conn, db_path


def main():
    parser = argparse.ArgumentParser(description="Manage Owner Center global ads")
    parser.add_argument("--db", default=DEFAULT_DB)
    sub = parser.add_subparsers(dest="action", required=True)
    add = sub.add_parser("add")
    add.add_argument("--title", required=True)
    add.add_argument("--body", required=True)
    add.add_argument("--url", required=True)
    add.add_argument("--placement", choices=["bot", "web", "both"], default="both")
    sub.add_parser("list")
    enable = sub.add_parser("enable")
    enable.add_argument("id", type=int)
    disable = sub.add_parser("disable")
    disable.add_argument("id", type=int)
    delete = sub.add_parser("delete")
    delete.add_argument("id", type=int)
    args = parser.parse_args()

    if args.action == "add":
        parsed = urlparse(args.url)
        if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
            raise SystemExit("Ad URL must be HTTPS and must not contain embedded credentials")
        if not 1 <= len(args.title) <= 80 or not 1 <= len(args.body) <= 300:
            raise SystemExit("Title must be 1-80 chars and body 1-300 chars")

    conn, db_path = connect(args.db)
    try:
        if args.action == "add":
            cur = conn.execute(
                "INSERT INTO global_ads(title,body,target_url,placement,enabled) VALUES(?,?,?,?,1)",
                (args.title, args.body, args.url, args.placement),
            )
            conn.commit()
            print(f"Created global ad #{cur.lastrowid}")
        elif args.action == "list":
            for row in conn.execute("SELECT id,title,placement,enabled,target_url FROM global_ads ORDER BY id DESC"):
                print(f"#{row['id']} | {'ON' if row['enabled'] else 'OFF'} | {row['placement']} | {row['title']} | {row['target_url']}")
        elif args.action == "enable":
            conn.execute("UPDATE global_ads SET enabled=1 WHERE id=?", (args.id,)); conn.commit()
            print(f"Enabled ad #{args.id}")
        elif args.action == "disable":
            conn.execute("UPDATE global_ads SET enabled=0 WHERE id=?", (args.id,)); conn.commit()
            print(f"Disabled ad #{args.id}")
        elif args.action == "delete":
            conn.execute("DELETE FROM global_ads WHERE id=?", (args.id,)); conn.commit()
            print(f"Deleted ad #{args.id}")
    finally:
        conn.close()
        try:
            os.chmod(db_path, 0o600)
            os.chmod(db_path.parent, 0o700)
        except OSError:
            pass


if __name__ == "__main__":
    main()
