from __future__ import annotations
import hashlib
import hmac
import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, Header, HTTPException, Depends
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.responses import HTMLResponse
from html import escape
from pydantic import BaseModel, ConfigDict, Field

from owner_center.schemas import TelemetryPayload

DB_PATH = Path(os.getenv("OWNER_CENTER_DB_PATH", "/var/lib/babaei-owner/owner.sqlite3"))
ADMIN_TOKEN = os.getenv("OWNER_CENTER_ADMIN_TOKEN", "")

app = FastAPI(title="Babaei Owner Center", docs_url=None, redoc_url=None)
_basic_auth = HTTPBasic(auto_error=False)


def _connect() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    conn = sqlite3.connect(DB_PATH, timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=15000")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


@contextmanager
def _connection():
    conn = _connect()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _init_db() -> None:
    with _connection() as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.executescript("""
        CREATE TABLE IF NOT EXISTS stores (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            store_key TEXT NOT NULL UNIQUE,
            display_name TEXT NOT NULL,
            token_hash TEXT NOT NULL UNIQUE,
            enabled INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            last_seen_at TEXT
        );
        CREATE TABLE IF NOT EXISTS telemetry (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            store_id INTEGER NOT NULL,
            collected_at TEXT NOT NULL,
            received_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            version TEXT NOT NULL,
            total_users INTEGER NOT NULL,
            total_orders INTEGER NOT NULL,
            total_revenue INTEGER NOT NULL,
            pending_payments INTEGER NOT NULL,
            sanaei_panels INTEGER NOT NULL,
            nexora_panels INTEGER NOT NULL,
            FOREIGN KEY(store_id) REFERENCES stores(id)
        );
        CREATE INDEX IF NOT EXISTS idx_telemetry_store_received
            ON telemetry(store_id, received_at DESC);
        CREATE TABLE IF NOT EXISTS global_ads (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            body TEXT NOT NULL,
            target_url TEXT NOT NULL,
            placement TEXT NOT NULL DEFAULT 'both',
            enabled INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        );
        """)
    try:
        os.chmod(DB_PATH, 0o600)
        os.chmod(DB_PATH.parent, 0o700)
    except OSError:
        pass


@app.on_event("startup")
def startup() -> None:
    _init_db()


@app.get("/healthz")
def healthz():
    return {"status": "ok"}


def _store_from_bearer(authorization: Optional[str] = Header(default=None)) -> sqlite3.Row:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Unauthorized")
    token = authorization[7:].strip()
    if len(token) < 32:
        raise HTTPException(status_code=401, detail="Unauthorized")
    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    with _connection() as conn:
        store = conn.execute(
            "SELECT id, store_key FROM stores WHERE token_hash=? AND enabled=1", (token_hash,)
        ).fetchone()
    if store is None:
        raise HTTPException(status_code=401, detail="Unauthorized")
    return store


@app.post("/api/v1/telemetry")
def receive_telemetry(payload: TelemetryPayload, store=Depends(_store_from_bearer)):
    with _connection() as conn:
        conn.execute("""
            INSERT INTO telemetry(store_id,collected_at,version,total_users,total_orders,
                total_revenue,pending_payments,sanaei_panels,nexora_panels)
            VALUES(?,?,?,?,?,?,?,?,?)
        """, (store["id"], payload.collected_at.isoformat(), payload.version,
              payload.total_users, payload.total_orders, payload.total_revenue,
              payload.pending_payments, payload.sanaei_panels, payload.nexora_panels))
        conn.execute("UPDATE stores SET last_seen_at=CURRENT_TIMESTAMP WHERE id=?", (store["id"],))
    return {"accepted": True}


@app.get("/api/v1/ads")
def get_global_ads(store=Depends(_store_from_bearer)):
    """Return approved global ad content to an authenticated store installation."""
    with _connection() as conn:
        ads = conn.execute(
            "SELECT id,title,body,target_url,placement FROM global_ads WHERE enabled=1 ORDER BY id DESC LIMIT 100"
        ).fetchall()
    return {"ads": [dict(row) for row in ads]}


def _require_owner_admin(authorization: Optional[str] = Header(default=None)) -> None:
    if not ADMIN_TOKEN or not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Unauthorized")
    supplied = authorization[7:].strip()
    if not hmac.compare_digest(supplied, ADMIN_TOKEN):
        raise HTTPException(status_code=401, detail="Unauthorized")


@app.get("/admin/summary", dependencies=[Depends(_require_owner_admin)])
def admin_summary():
    """Return only store-level aggregate metrics; never customer-level records."""
    with _connection() as conn:
        stores = conn.execute("""
            SELECT s.store_key, s.display_name, s.enabled, s.created_at, s.last_seen_at,
                   t.collected_at, t.received_at, t.version, t.total_users,
                   t.total_orders, t.total_revenue, t.pending_payments,
                   t.sanaei_panels, t.nexora_panels
            FROM stores s
            LEFT JOIN telemetry t ON t.id=(
                SELECT t2.id FROM telemetry t2 WHERE t2.store_id=s.id
                ORDER BY t2.received_at DESC, t2.id DESC LIMIT 1
            )
            ORDER BY s.created_at DESC
        """).fetchall()
    items = [dict(row) for row in stores]
    totals = {
        "stores": len(items),
        "users": sum(int(item.get("total_users") or 0) for item in items),
        "orders": sum(int(item.get("total_orders") or 0) for item in items),
        "gross_total": sum(int(item.get("total_revenue") or 0) for item in items),
        "pending_payments": sum(int(item.get("pending_payments") or 0) for item in items),
    }
    return {"stores": items, "totals": totals}

def _require_owner_basic(credentials: Optional[HTTPBasicCredentials] = Depends(_basic_auth)) -> None:
    if not ADMIN_TOKEN or credentials is None:
        raise HTTPException(status_code=401, detail="Unauthorized",
                            headers={"WWW-Authenticate": "Basic"})
    valid_user = hmac.compare_digest(credentials.username, "owner")
    valid_token = hmac.compare_digest(credentials.password, ADMIN_TOKEN)
    if not (valid_user and valid_token):
        raise HTTPException(status_code=401, detail="Unauthorized",
                            headers={"WWW-Authenticate": "Basic"})


@app.get("/admin", response_class=HTMLResponse, dependencies=[Depends(_require_owner_basic)])
def admin_dashboard():
    data = admin_summary()
    rows = []
    for store in data["stores"]:
        rows.append(
            "<tr>"
            f"<td>{escape(str(store['display_name']))}</td>"
            f"<td><code>{escape(str(store['store_key']))}</code></td>"
            f"<td>{escape(str(store.get('version') or '—'))}</td>"
            f"<td>{int(store.get('total_users') or 0):,}</td>"
            f"<td>{int(store.get('total_orders') or 0):,}</td>"
            f"<td>{int(store.get('total_revenue') or 0):,}</td>"
            f"<td>{int(store.get('pending_payments') or 0):,}</td>"
            f"<td>{escape(str(store.get('last_seen_at') or '—'))}</td>"
            "</tr>"
        )
    body = "".join(rows) or '<tr><td colspan="8">No stores registered.</td></tr>'
    return HTMLResponse(
        "<!doctype html><html lang='en'><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<title>Babaei Owner Center</title>"
        "<style>body{font:15px system-ui;margin:2rem;background:#111;color:#eee}"
        "h1{color:#e00000}.stats{display:flex;gap:12px;flex-wrap:wrap}.stat{background:#1b1b1b;padding:12px 16px;border-radius:10px;min-width:120px}.stat b{display:block;font-size:22px;color:#ff6666}table{border-collapse:collapse;width:100%;margin-top:1.5rem}"
        "th,td{border-bottom:1px solid #444;padding:.7rem;text-align:left}"
        "th{color:#aaa}code{color:#ff7777}</style>"
        "<h1>Babaei Owner Center</h1><p>Aggregate store metrics only. No customer records are available here.</p>"
        f"<section class='stats'><div class='stat'>Stores<b>{data['totals']['stores']:,}</b></div>"
        f"<div class='stat'>Users<b>{data['totals']['users']:,}</b></div>"
        f"<div class='stat'>Orders<b>{data['totals']['orders']:,}</b></div>"
        f"<div class='stat'>Gross total<b>{data['totals']['gross_total']:,}</b></div>"
        f"<div class='stat'>Pending<b>{data['totals']['pending_payments']:,}</b></div></section>"
        "<table><thead><tr><th>Store</th><th>Key</th><th>Version</th><th>Users</th>"
        "<th>Orders</th><th>Gross total</th><th>Pending</th><th>Last seen</th></tr></thead>"
        f"<tbody>{body}</tbody></table></html>"
    )

