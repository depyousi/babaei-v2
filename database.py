from __future__ import annotations
import aiosqlite
import logging
import os
import sqlite3
from pathlib import Path
from typing import Optional
from config import cfg

logger = logging.getLogger(__name__)
DB = cfg.db_path


async def init_db() -> None:
    Path(DB).parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    async with aiosqlite.connect(DB, timeout=15) as db:
        await db.execute("PRAGMA journal_mode=WAL")
        await db.execute("PRAGMA synchronous=NORMAL")
        await db.execute("PRAGMA busy_timeout=15000")
        await db.execute("PRAGMA foreign_keys=ON")
        await db.executescript("""
        PRAGMA journal_mode=WAL;
        PRAGMA cache_size=-8000;
        PRAGMA synchronous=NORMAL;
        PRAGMA temp_store=MEMORY;

        CREATE TABLE IF NOT EXISTS users (
            telegram_id INTEGER PRIMARY KEY,
            username TEXT,
            full_name TEXT,
            joined_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS wallets (
            telegram_id INTEGER PRIMARY KEY,
            balance INTEGER NOT NULL DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS transactions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            telegram_id INTEGER NOT NULL,
            amount INTEGER NOT NULL,
            description TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS pending_payments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            telegram_id INTEGER NOT NULL,
            amount INTEGER NOT NULL,
            receipt_file_id TEXT,
            purpose TEXT,
            meta TEXT,
            status TEXT NOT NULL DEFAULT 'pending',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            reviewed_at TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS free_trials (
            telegram_id INTEGER PRIMARY KEY,
            client_email TEXT NOT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS reminder_sent (
            telegram_id INTEGER NOT NULL,
            client_email TEXT NOT NULL,
            reason TEXT NOT NULL,
            sent_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            PRIMARY KEY (telegram_id, client_email, reason)
        );
        CREATE TABLE IF NOT EXISTS bot_settings (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS referrals (
            inviter_id INTEGER NOT NULL,
            invitee_id INTEGER NOT NULL PRIMARY KEY,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS discount_codes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            code TEXT NOT NULL UNIQUE,
            percent INTEGER NOT NULL,
            max_uses INTEGER NOT NULL DEFAULT 1,
            used_count INTEGER NOT NULL DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS discount_uses (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            code TEXT NOT NULL,
            telegram_id INTEGER NOT NULL,
            used_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(code, telegram_id)
        );
        CREATE TABLE IF NOT EXISTS broadcast_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            message TEXT,
            sent_count INTEGER DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        CREATE TABLE IF NOT EXISTS orders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            telegram_id INTEGER NOT NULL,
            client_email TEXT NOT NULL,
            gb INTEGER NOT NULL,
            amount_paid INTEGER NOT NULL,
            order_type TEXT NOT NULL DEFAULT 'new',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
        """)
        await db.commit()
    # Apply additive versioned migrations after the legacy baseline schema exists.
    from migrations import migration_001_multi_panel, migration_002_ads, migration_003_fsm
    migration_db = sqlite3.connect(DB, timeout=15)
    try:
        migration_001_multi_panel.apply(migration_db)
        migration_002_ads.apply(migration_db)
        migration_003_fsm.apply(migration_db)
    finally:
        migration_db.close()
    logger.info("DB ready: %s", DB)


async def upsert_user(telegram_id: int, username: Optional[str], full_name: str) -> None:
    async with aiosqlite.connect(DB, timeout=15) as db:
        await db.execute(
            "INSERT INTO users(telegram_id,username,full_name) VALUES(?,?,?) "
            "ON CONFLICT(telegram_id) DO UPDATE SET username=excluded.username, full_name=excluded.full_name",
            (telegram_id, username, full_name),
        )
        await db.execute("INSERT OR IGNORE INTO wallets(telegram_id,balance) VALUES(?,0)", (telegram_id,))
        await db.commit()


async def get_balance(telegram_id: int) -> int:
    async with aiosqlite.connect(DB, timeout=15) as db:
        async with db.execute("SELECT balance FROM wallets WHERE telegram_id=?", (telegram_id,)) as cur:
            row = await cur.fetchone()
            return row[0] if row else 0


async def add_balance(telegram_id: int, amount: int, description: str = "") -> int:
    async with aiosqlite.connect(DB, timeout=15) as db:
        await db.execute("INSERT OR IGNORE INTO wallets(telegram_id, balance) VALUES(?,0)", (telegram_id,))
        await db.execute("UPDATE wallets SET balance=balance+? WHERE telegram_id=?", (amount, telegram_id))
        await db.execute(
            "INSERT INTO transactions(telegram_id,amount,description) VALUES(?,?,?)",
            (telegram_id, amount, description),
        )
        await db.commit()
        async with db.execute("SELECT balance FROM wallets WHERE telegram_id=?", (telegram_id,)) as cur:
            row = await cur.fetchone()
            return row[0] if row else 0


async def debit_balance(telegram_id: int, amount: int, description: str = "") -> bool:
    """Atomically debit a wallet only when the full amount is available."""
    amount = int(amount)
    if amount < 0:
        raise ValueError("Debit amount cannot be negative")
    if amount == 0:
        return True
    async with aiosqlite.connect(DB, timeout=15) as db:
        await db.execute("BEGIN IMMEDIATE")
        try:
            cur = await db.execute(
                "UPDATE wallets SET balance=balance-? WHERE telegram_id=? AND balance>=?",
                (amount, telegram_id, amount),
            )
            if cur.rowcount != 1:
                await db.rollback()
                return False
            await db.execute(
                "INSERT INTO transactions(telegram_id,amount,description) VALUES(?,?,?)",
                (telegram_id, -amount, description),
            )
            await db.commit()
            return True
        except Exception:
            await db.rollback()
            raise


async def create_pending_payment(
    telegram_id: int, amount: int, receipt_file_id: str, purpose: str, meta: str = "",
    panel_key: str = "default", wallet_used: int = 0
) -> int:
    """Create a receipt and reserve any wallet portion in one SQLite transaction."""
    wallet_used = int(wallet_used)
    if wallet_used < 0:
        raise ValueError("wallet_used cannot be negative")
    async with aiosqlite.connect(DB, timeout=15) as db:
        await db.execute("BEGIN IMMEDIATE")
        try:
            if wallet_used:
                await db.execute(
                    "INSERT OR IGNORE INTO wallets(telegram_id,balance) VALUES(?,0)",
                    (telegram_id,),
                )
                cur = await db.execute(
                    "UPDATE wallets SET balance=balance-? WHERE telegram_id=? AND balance>=?",
                    (wallet_used, telegram_id, wallet_used),
                )
                if cur.rowcount != 1:
                    raise ValueError("Wallet balance changed; restart checkout")
                await db.execute(
                    "INSERT INTO transactions(telegram_id,amount,description) VALUES(?,?,?)",
                    (telegram_id, -wallet_used, "رزرو موجودی برای پرداخت در انتظار تایید"),
                )
            cur = await db.execute(
                "INSERT INTO pending_payments(telegram_id,amount,receipt_file_id,purpose,meta,panel_key) VALUES(?,?,?,?,?,?)",
                (telegram_id, amount, receipt_file_id, purpose, meta, panel_key),
            )
            await db.commit()
            return cur.lastrowid
        except Exception:
            await db.rollback()
            raise


async def get_pending_payment(payment_id: int):
    async with aiosqlite.connect(DB, timeout=15) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT * FROM pending_payments WHERE id=?", (payment_id,)) as cur:
            return await cur.fetchone()


async def claim_pending_payment(payment_id: int) -> bool:
    async with aiosqlite.connect(DB, timeout=15) as db:
        cur = await db.execute(
            "UPDATE pending_payments SET status='processing' WHERE id=? AND status='pending'",
            (payment_id,),
        )
        await db.commit()
        return cur.rowcount == 1


async def update_payment_status(payment_id: int, status: str) -> None:
    async with aiosqlite.connect(DB, timeout=15) as db:
        await db.execute(
            "UPDATE pending_payments SET status=?,reviewed_at=CURRENT_TIMESTAMP WHERE id=?",
            (status, payment_id),
        )
        await db.commit()


async def has_free_trial(telegram_id: int, panel_key: str = "default") -> bool:
    async with aiosqlite.connect(DB, timeout=15) as db:
        async with db.execute("SELECT 1 FROM free_trials WHERE telegram_id=? AND panel_key=?", (telegram_id, panel_key)) as cur:
            return await cur.fetchone() is not None


async def claim_free_trial(telegram_id: int, panel_key: str = "default") -> bool:
    """Atomically reserve the one free trial allowed per user and panel."""
    async with aiosqlite.connect(DB, timeout=15) as db:
        await db.execute("BEGIN IMMEDIATE")
        await db.execute(
            "DELETE FROM free_trials WHERE telegram_id=? AND panel_key=? AND client_email='__pending__' "
            "AND created_at < datetime('now','-15 minutes')",
            (telegram_id, panel_key),
        )
        cur = await db.execute(
            "INSERT OR IGNORE INTO free_trials(telegram_id,panel_key,client_email) VALUES(?,?,?)",
            (telegram_id, panel_key, "__pending__"),
        )
        await db.commit()
        return cur.rowcount == 1


async def complete_free_trial(telegram_id: int, client_email: str, panel_key: str = "default") -> bool:
    async with aiosqlite.connect(DB, timeout=15) as db:
        cur = await db.execute(
            "UPDATE free_trials SET client_email=? WHERE telegram_id=? AND panel_key=? AND client_email='__pending__'",
            (client_email, telegram_id, panel_key),
        )
        await db.commit()
        return cur.rowcount == 1


async def release_free_trial(telegram_id: int, panel_key: str = "default") -> None:
    async with aiosqlite.connect(DB, timeout=15) as db:
        await db.execute(
            "DELETE FROM free_trials WHERE telegram_id=? AND panel_key=? AND client_email='__pending__'",
            (telegram_id, panel_key),
        )
        await db.commit()


async def record_free_trial(telegram_id: int, client_email: str, panel_key: str = "default") -> None:
    async with aiosqlite.connect(DB, timeout=15) as db:
        await db.execute(
            "INSERT OR IGNORE INTO free_trials(telegram_id,panel_key,client_email) VALUES(?,?,?)",
            (telegram_id, panel_key, client_email),
        )
        await db.commit()


async def create_order(
    telegram_id: int, client_email: str, gb: float, amount_paid: int, order_type: str = "new",
    panel_key: str = "default", product_id: Optional[int] = None
) -> int:
    async with aiosqlite.connect(DB, timeout=15) as db:
        cur = await db.execute(
            "INSERT INTO orders(telegram_id,client_email,gb,amount_paid,order_type,panel_key,product_id) VALUES(?,?,?,?,?,?,?)",
            (telegram_id, client_email, gb, amount_paid, order_type, panel_key, product_id),
        )
        await db.commit()
        return cur.lastrowid


async def user_owns_service(telegram_id: int, client_email: str, panel_key: str = "default") -> bool:
    async with aiosqlite.connect(DB, timeout=15) as db:
        async with db.execute(
            "SELECT 1 FROM orders WHERE telegram_id=? AND client_email=? AND panel_key=? LIMIT 1",
            (telegram_id, client_email, panel_key),
        ) as cur:
            return await cur.fetchone() is not None


async def get_user_orders(telegram_id: int):
    async with aiosqlite.connect(DB, timeout=15) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(
            "SELECT DISTINCT panel_key, client_email FROM orders WHERE telegram_id=?", (telegram_id,)
        ) as cur:
            return await cur.fetchall()

async def create_discount_code(code: str, percent: int, max_uses: int) -> None:
    async with aiosqlite.connect(DB, timeout=15) as db:
        await db.execute(
            "INSERT INTO discount_codes(code,percent,max_uses) VALUES(?,?,?)",
            (code.upper(), percent, max_uses),
        )
        await db.commit()


async def get_discount_code(code: str):
    async with aiosqlite.connect(DB, timeout=15) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(
            "SELECT * FROM discount_codes WHERE code=? AND used_count < max_uses",
            (code.upper(),)
        ) as cur:
            return await cur.fetchone()


async def use_discount_code(code: str, telegram_id: int) -> bool:
    async with aiosqlite.connect(DB, timeout=15) as db:
        try:
            await db.execute(
                "INSERT INTO discount_uses(code,telegram_id) VALUES(?,?)",
                (code.upper(), telegram_id)
            )
            await db.execute(
                "UPDATE discount_codes SET used_count=used_count+1 WHERE code=?",
                (code.upper(),)
            )
            await db.commit()
            return True
        except Exception:
            return False


async def delete_discount_code(code: str) -> None:
    async with aiosqlite.connect(DB, timeout=15) as db:
        await db.execute("DELETE FROM discount_codes WHERE code=?", (code.upper(),))
        await db.commit()


async def list_discount_codes():
    async with aiosqlite.connect(DB, timeout=15) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT * FROM discount_codes ORDER BY id DESC") as cur:
            return await cur.fetchall()

async def get_all_user_ids():
    async with aiosqlite.connect(DB, timeout=15) as db:
        async with db.execute(
            "SELECT telegram_id FROM wallets"
        ) as cur:
            rows = await cur.fetchall()
            return [r[0] for r in rows]



async def get_expiring_orders():
    async with aiosqlite.connect(DB, timeout=15) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("""
            SELECT o.telegram_id, o.client_email, o.panel_key
            FROM orders o
            JOIN (SELECT panel_key, client_email, MAX(id) AS latest_id
                  FROM orders GROUP BY panel_key, client_email) latest
              ON latest.latest_id = o.id
        """) as cur:
            return await cur.fetchall()


async def add_referral(inviter_id: int, invitee_id: int) -> bool:
    async with aiosqlite.connect(DB, timeout=15) as db:
        try:
            await db.execute(
                "INSERT OR IGNORE INTO referrals(inviter_id, invitee_id) VALUES(?,?)",
                (inviter_id, invitee_id),
            )
            await db.commit()
            return True
        except Exception:
            return False


async def get_inviter(invitee_id: int) -> Optional[int]:
    async with aiosqlite.connect(DB, timeout=15) as db:
        async with db.execute(
            "SELECT inviter_id FROM referrals WHERE invitee_id=?", (invitee_id,)
        ) as cur:
            row = await cur.fetchone()
            return row[0] if row else None


async def get_referral_count(inviter_id: int) -> int:
    async with aiosqlite.connect(DB, timeout=15) as db:
        async with db.execute(
            "SELECT COUNT(*) FROM referrals WHERE inviter_id=?", (inviter_id,)
        ) as cur:
            row = await cur.fetchone()
            return row[0] if row else 0


async def get_user(telegram_id: int):
    async with aiosqlite.connect(DB, timeout=15) as db:
        async with db.execute(
            "SELECT telegram_id FROM users WHERE telegram_id=?", (telegram_id,)
        ) as cur:
            return await cur.fetchone()


async def get_setting(key: str, default: str = "") -> str:
    async with aiosqlite.connect(DB, timeout=15) as db:
        async with db.execute("SELECT value FROM bot_settings WHERE key=?", (key,)) as cur:
            row = await cur.fetchone()
            return row[0] if row else default


async def set_setting(key: str, value: str) -> None:
    async with aiosqlite.connect(DB, timeout=15) as db:
        await db.execute(
            "INSERT INTO bot_settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, value),
        )
        await db.commit()


async def has_reminder_sent(telegram_id: int, client_email: str, reason: str, panel_key: str = "default") -> bool:
    async with aiosqlite.connect(DB, timeout=15) as db:
        async with db.execute(
            "SELECT 1 FROM reminder_sent WHERE telegram_id=? AND panel_key=? AND client_email=? AND reason=?",
            (telegram_id, panel_key, client_email, reason)
        ) as cur:
            return await cur.fetchone() is not None


async def mark_reminder_sent(telegram_id: int, client_email: str, reason: str, panel_key: str = "default") -> None:
    async with aiosqlite.connect(DB, timeout=15) as db:
        await db.execute(
            "INSERT OR IGNORE INTO reminder_sent(telegram_id,panel_key,client_email,reason) VALUES(?,?,?,?)",
            (telegram_id, panel_key, client_email, reason)
        )
        await db.commit()


async def clear_reminder(telegram_id: int, client_email: str, panel_key: str = "default") -> None:
    async with aiosqlite.connect(DB, timeout=15) as db:
        await db.execute(
            "DELETE FROM reminder_sent WHERE telegram_id=? AND panel_key=? AND client_email=?",
            (telegram_id, panel_key, client_email)
        )
        await db.commit()


async def list_service_products(enabled_only: bool = False):
    async with aiosqlite.connect(DB, timeout=15) as db:
        db.row_factory = aiosqlite.Row
        query = "SELECT * FROM service_products"
        if enabled_only:
            query += " WHERE enabled=1"
        query += " ORDER BY id DESC"
        async with db.execute(query) as cur:
            return await cur.fetchall()


async def get_service_product(product_id: int):
    async with aiosqlite.connect(DB, timeout=15) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT * FROM service_products WHERE id=?", (product_id,)) as cur:
            return await cur.fetchone()


async def create_service_product(name: str, panel_key: str, traffic_gb: float,
                                 duration_days: int, price: int,
                                 settings_json: str = "{}") -> int:
    async with aiosqlite.connect(DB, timeout=15) as db:
        cur = await db.execute(
            "INSERT INTO service_products(name,panel_key,traffic_gb,duration_days,price,settings_json) VALUES(?,?,?,?,?,?)",
            (name, panel_key, traffic_gb, duration_days, price, settings_json),
        )
        await db.commit()
        return cur.lastrowid


async def delete_service_product(product_id: int) -> None:
    async with aiosqlite.connect(DB, timeout=15) as db:
        await db.execute("DELETE FROM service_products WHERE id=?", (product_id,))
        await db.commit()


async def list_store_ads():
    async with aiosqlite.connect(DB, timeout=15) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute("SELECT * FROM store_ads ORDER BY id DESC") as cur:
            return [dict(row) for row in await cur.fetchall()]


async def create_store_ad(title: str, body: str, target_url: str, placement: str) -> int:
    async with aiosqlite.connect(DB, timeout=15) as db:
        cur = await db.execute(
            "INSERT INTO store_ads(title,body,target_url,placement,enabled) VALUES(?,?,?,?,1)",
            (title, body, target_url, placement),
        )
        await db.commit()
        return cur.lastrowid


async def toggle_store_ad(ad_id: int) -> None:
    async with aiosqlite.connect(DB, timeout=15) as db:
        await db.execute("UPDATE store_ads SET enabled=CASE enabled WHEN 1 THEN 0 ELSE 1 END WHERE id=?", (ad_id,))
        await db.commit()


async def delete_store_ad(ad_id: int) -> None:
    async with aiosqlite.connect(DB, timeout=15) as db:
        await db.execute("DELETE FROM store_ads WHERE id=?", (ad_id,))
        await db.commit()


async def get_active_ads(placement: str, limit: int = 3) -> list[dict]:
    if placement not in {"bot", "web"}:
        return []
    from urllib.parse import urlparse
    owner_ads_enabled = (
        os.getenv("OWNER_CENTER_INSTALLATION_ROLE", "customer").strip().lower() == "owner"
        and os.getenv("OWNER_CENTER_ADS_ENABLED", "0").strip() == "1"
    )
    async with aiosqlite.connect(DB, timeout=15) as db:
        db.row_factory = aiosqlite.Row
        async with db.execute(
            "SELECT id,title,body,target_url,placement,'store' AS source FROM store_ads "
            "WHERE enabled=1 AND placement IN (?, 'both') ORDER BY id DESC LIMIT ?",
            (placement, limit),
        ) as cur:
            store_ads = [dict(row) for row in await cur.fetchall()]
        owner_ads = []
        if owner_ads_enabled:
            async with db.execute(
                "SELECT remote_id AS id,title,body,target_url,placement,'owner' AS source "
                "FROM global_ads_cache WHERE enabled=1 AND placement IN (?, 'both') "
                "ORDER BY remote_id DESC LIMIT ?",
                (placement, limit),
            ) as cur:
                owner_ads = [dict(row) for row in await cur.fetchall()]
    safe_ads = []
    for ad in owner_ads + store_ads:
        parsed = urlparse(str(ad.get("target_url", "")))
        if parsed.scheme == "https" and parsed.hostname and not parsed.username and not parsed.password:
            safe_ads.append(ad)
    if owner_ads_enabled:
        safe_owner = [ad for ad in safe_ads if ad["source"] == "owner"]
        safe_store = [ad for ad in safe_ads if ad["source"] == "store"]
        if safe_owner and safe_store:
            return safe_owner[:1] + safe_store[:max(0, limit - 1)]
        return (safe_owner or safe_store)[:max(0, int(limit))]
    return [ad for ad in safe_ads if ad["source"] == "store"][:max(0, int(limit))]
