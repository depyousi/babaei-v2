from __future__ import annotations
import asyncio
import json
import logging
import html
import os
import re
import secrets
import sys
import time
from pathlib import Path

import aiosqlite
import httpx
from fastapi import FastAPI, Request, Form, HTTPException
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
BOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BOT_DIR))

from config import cfg
from services.panel_runtime import get_panel
from utils.qr import make_qr

APP_DIR = Path(__file__).resolve().parent
def _csrf_context(request: Request) -> dict:
    token = request.cookies.get("session", "")
    session = SESSIONS.get(token, {}) if token else {}
    return {"csrf_token": session.get("csrf", ""),
            "ads": getattr(request.state, "ads", [])}


templates = Jinja2Templates(directory=str(APP_DIR / "templates"),
                             context_processors=[_csrf_context])

app = FastAPI(title="Babaei Admin Panel")
app.mount("/static", StaticFiles(directory=str(APP_DIR / "static")), name="static")


@app.on_event("startup")
async def initialize_database() -> None:
    from database import init_db
    await init_db()


@app.get("/healthz")
async def healthz():
    return {"status": "ok"}

DB_PATH = str(BOT_DIR / cfg.db_path)

PANEL_ADMIN_USER = os.getenv("PANEL_ADMIN_USER", "").strip()
PANEL_ADMIN_PASSWORD_HASH = os.getenv("PANEL_ADMIN_PASSWORD_HASH", "").strip()

SESSIONS: dict[str, dict[str, float | str]] = {}
LOGIN_FAILURES: dict[str, list[float]] = {}
SESSION_TTL = 60 * 60 * 12
LOGIN_WINDOW = 15 * 60
LOGIN_MAX_FAILURES = 5


def new_session() -> str:
    token = secrets.token_urlsafe(32)
    SESSIONS[token] = {"expires": time.time() + SESSION_TTL,
                       "csrf": secrets.token_urlsafe(32)}
    return token


def check_session(request: Request) -> bool:
    token = request.cookies.get("session")
    if not token or token not in SESSIONS:
        return False
    if float(SESSIONS[token]["expires"]) < time.time():
        del SESSIONS[token]
        return False
    return True


@app.middleware("http")
async def csrf_protection(request: Request, call_next):
    try:
        if request.url.path != "/healthz":
            from database import get_active_ads
            request.state.ads = await get_active_ads("web", limit=2)
        else:
            request.state.ads = []
    except Exception:
        request.state.ads = []
    if request.method == "POST":
        session_cookie = request.cookies.get("session")
        if session_cookie and check_session(request):
            # Read and replay the body before passing the request downstream.
            # BaseHTTPMiddleware creates a second Request for the endpoint; without
            # replaying the ASGI receive stream, form fields consumed here disappear
            # and FastAPI reports every required Form(...) field as missing (422).
            body = await request.body()

            async def replay_body():
                return {"type": "http.request", "body": body, "more_body": False}

            request._receive = replay_body
            form = await request.form()
            supplied = request.headers.get("x-csrf-token") or str(form.get("_csrf", ""))
            expected = str(SESSIONS[session_cookie]["csrf"])
            if not secrets.compare_digest(supplied, expected):
                return Response("CSRF validation failed", status_code=403)
    return await call_next(request)


ENV_PATH = Path(os.getenv("BABAIE_ENV_FILE", str(BOT_DIR / ".env"))).resolve()


def _unquote_env_value(value: str) -> str:
    v = value.strip()
    if len(v) >= 2 and v[0] == v[-1] and v[0] in ('"', "'"):
        inner = v[1:-1]
        if v[0] == '"':
            inner = inner.replace('\\"', '"').replace('\\\\', '\\')
        return inner
    return v


def _quote_env_value(value: str) -> str:
    """Always wrap in double quotes so values with spaces/special chars are
    safe for python-dotenv and systemd EnvironmentFile parsing."""
    escaped = value.replace('\\', '\\\\').replace('"', '\\"')
    return f'"{escaped}"'


def env_get_all() -> dict[str, str]:
    """Read the .env file into an ordered dict, preserving line order for rewriting."""
    result: dict[str, str] = {}
    if ENV_PATH.exists():
        for line in ENV_PATH.read_text(encoding="utf-8").splitlines():
            if not line or line.strip().startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            result[key.strip()] = _unquote_env_value(value)
    return result


def env_get(key: str, default: str = "") -> str:
    return env_get_all().get(key, default)


def env_set_many(updates: dict[str, str]) -> None:
    """Atomically update the private environment file without partial writes."""
    lines = ENV_PATH.read_text(encoding="utf-8").splitlines() if ENV_PATH.exists() else []
    seen = set()
    for i, line in enumerate(lines):
        if not line or line.strip().startswith("#") or "=" not in line:
            continue
        key = line.split("=", 1)[0].strip()
        if key in updates:
            lines[i] = f"{key}={_quote_env_value(updates[key])}"
            seen.add(key)
    for key, value in updates.items():
        if key not in seen:
            lines.append(f"{key}={_quote_env_value(value)}")
    ENV_PATH.parent.mkdir(parents=True, exist_ok=True)
    temp_path = ENV_PATH.with_name(ENV_PATH.name + ".tmp")
    with temp_path.open("w", encoding="utf-8") as stream:
        stream.write("\n".join(lines) + "\n")
        stream.flush()
        os.fsync(stream.fileno())
    os.chmod(temp_path, 0o660)
    os.replace(temp_path, ENV_PATH)


def enable_bot() -> None:
    """Enable only the dedicated bot unit after its first-run configuration is complete."""
    import subprocess
    result = subprocess.run(
        ["sudo", "-n", "/usr/bin/systemctl", "enable", "babaei-v2-bot.service"],
        check=False, timeout=20, capture_output=True, text=True,
    )
    if result.returncode != 0:
        raise RuntimeError("The bot service could not be enabled")


def restart_bot() -> bool:
    """Enable and restart only the dedicated bot unit."""
    import subprocess
    try:
        enable_bot()
        result = subprocess.run(
            ["sudo", "-n", "/usr/bin/systemctl", "restart", "babaei-v2-bot.service"],
            check=False, timeout=20, capture_output=True, text=True,
        )
        if result.returncode != 0:
            raise RuntimeError("The bot service could not be restarted")
        return True
    except Exception:
        logging.getLogger(__name__).exception("Could not enable/restart babaei-v2-bot.service")
        return False


async def db():
    conn = await aiosqlite.connect(DB_PATH, timeout=15)
    conn.row_factory = aiosqlite.Row
    return conn


def _telegram_proxy() -> str | None:
    direct = env_get("TELEGRAM_PROXY_URL", "").strip()
    if direct:
        return direct
    host = env_get("PROXY_HOST", cfg.proxy_host).strip()
    port = env_get("PROXY_PORT", cfg.proxy_port).strip()
    return f"socks5://{host}:{port}" if host and port else None


def _telegram_bot_token() -> str:
    return env_get("BOT_TOKEN", cfg.bot_token).strip()


def _telegram_admin_ids() -> list[int]:
    raw = env_get("ADMIN_IDS", "")
    return [int(value.strip()) for value in raw.split(",")
            if value.strip().lstrip("-").isdigit()]


async def send_telegram_message(chat_id: int, text: str) -> bool:
    url = f"https://api.telegram.org/bot{_telegram_bot_token()}/sendMessage"
    payload = {"chat_id": chat_id, "text": text, "parse_mode": "HTML"}
    try:
        async with httpx.AsyncClient(proxy=_telegram_proxy(), timeout=15) as client:
            r = await client.post(url, json=payload)
            return r.status_code == 200
    except Exception:
        return False


async def send_telegram_photo(chat_id: int, photo_bytes: bytes, caption: str = "") -> None:
    url = f"https://api.telegram.org/bot{_telegram_bot_token()}/sendPhoto"
    files = {"photo": ("qr.png", photo_bytes, "image/png")}
    data = {"chat_id": str(chat_id)}
    if caption:
        data["caption"] = caption
    try:
        async with httpx.AsyncClient(proxy=_telegram_proxy(), timeout=20) as client:
            await client.post(url, data=data, files=files)
    except Exception:
        pass


async def send_log(text: str) -> None:
    channel_id = int(env_get("LOG_CHANNEL_ID", str(cfg.log_channel_id or 0)) or 0)
    if not channel_id:
        return
    await send_telegram_message(channel_id, text)


async def get_setting(conn: aiosqlite.Connection, key: str, default: str = "") -> str:
    async with conn.execute("SELECT value FROM bot_settings WHERE key=?", (key,)) as cur:
        row = await cur.fetchone()
        return row["value"] if row else default


async def set_setting(conn: aiosqlite.Connection, key: str, value: str) -> None:
    await conn.execute(
        "INSERT INTO bot_settings(key,value) VALUES(?,?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, value),
    )
    await conn.commit()


async def clear_reminder(conn: aiosqlite.Connection, telegram_id: int, client_email: str,
                         panel_key: str = "default") -> None:
    await conn.execute(
        "DELETE FROM reminder_sent WHERE telegram_id=? AND panel_key=? AND client_email=?",
        (telegram_id, panel_key, client_email),
    )


async def apply_referral_bonus(conn: aiosqlite.Connection, tg_id: int, amount: int) -> None:
    referral_enabled = await get_setting(conn, "referral_enabled", "1")
    if referral_enabled != "1":
        return

    async with conn.execute(
        "SELECT inviter_id FROM referrals WHERE invitee_id=?", (tg_id,)
    ) as cur:
        row = await cur.fetchone()
    if not row:
        return

    inviter_id = row["inviter_id"]
    bonus = int(amount * 0.05)
    if bonus <= 0:
        return

    await conn.execute(
        "INSERT OR IGNORE INTO wallets(telegram_id, balance) VALUES(?, 0)", (inviter_id,)
    )
    await conn.execute(
        "UPDATE wallets SET balance = balance + ? WHERE telegram_id = ?", (bonus, inviter_id)
    )
    await conn.execute(
        "INSERT INTO transactions(telegram_id, amount, description) VALUES(?, ?, ?)",
        (inviter_id, bonus, f"پاداش ۵٪ دعوت کاربر {tg_id}"),
    )
    await conn.commit()

    async with conn.execute(
        "SELECT balance FROM wallets WHERE telegram_id=?", (inviter_id,)
    ) as cur:
        inviter_bal = (await cur.fetchone())["balance"]

    await send_telegram_message(
        inviter_id,
        f"🎁 <b>پاداش دعوت!</b>\n\n"
        f"یکی از دوستانی که دعوت کردید اولین شارژ کیف پولش را انجام داد.\n"
        f"💰 <b>{bonus:,} تومان</b> (۵٪) به کیف پول شما اضافه شد!\n"
        f"💳 موجودی جدید: {inviter_bal:,} تومان",
    )
    await send_log(
        f"🎁 <b>پاداش دعوت</b>\n\n"
        f"👤 دعوت‌کننده: <code>{inviter_id}</code>\n"
        f"👤 دعوت‌شده: <code>{tg_id}</code>\n"
        f"💰 مبلغ شارژ: {amount:,} تومان\n"
        f"🎁 پاداش ۵٪: {bonus:,} تومان"
    )
    await conn.execute("DELETE FROM referrals WHERE invitee_id=?", (tg_id,))
    await conn.commit()

@app.get("/login", response_class=HTMLResponse)
async def login_page(request: Request):
    if check_session(request):
        return RedirectResponse("/", status_code=303)
    return templates.TemplateResponse("login.html", {"request": request, "error": None})


def _login_allowed(remote: str) -> bool:
    now = time.time()
    recent = [stamp for stamp in LOGIN_FAILURES.get(remote, []) if now - stamp < LOGIN_WINDOW]
    LOGIN_FAILURES[remote] = recent
    return len(recent) < LOGIN_MAX_FAILURES


def _record_login_failure(remote: str) -> None:
    LOGIN_FAILURES.setdefault(remote, []).append(time.time())


@app.post("/login")
async def login_submit(request: Request, username: str = Form(...), password: str = Form(...)):
    remote = request.client.host if request.client else "unknown"
    if not _login_allowed(remote):
        return templates.TemplateResponse(
            "login.html", {"request": request, "error": "تلاش‌های ورود بیش از حد مجاز است؛ کمی بعد دوباره امتحان کنید."},
            status_code=429,
        )
    from utils.passwords import verify_password
    if (PANEL_ADMIN_USER and PANEL_ADMIN_PASSWORD_HASH
            and secrets.compare_digest(username, PANEL_ADMIN_USER)
            and verify_password(password, PANEL_ADMIN_PASSWORD_HASH)):
        LOGIN_FAILURES.pop(remote, None)
        token = new_session()
        resp = RedirectResponse("/", status_code=303)
        resp.set_cookie("session", token, httponly=True, secure=True,
                        samesite="lax", max_age=SESSION_TTL, path="/")
        return resp
    _record_login_failure(remote)
    return templates.TemplateResponse(
        "login.html", {"request": request, "error": "نام کاربری یا رمز عبور اشتباه است."}
    )


@app.post("/logout")
async def logout(request: Request):
    token = request.cookies.get("session")
    if token:
        SESSIONS.pop(token, None)
    resp = RedirectResponse("/login", status_code=303)
    resp.delete_cookie("session")
    return resp

@app.get("/", response_class=HTMLResponse)
async def dashboard(request: Request):
    if not check_session(request):
        return RedirectResponse("/login", status_code=303)

    conn = await db()
    try:
        async with conn.execute("SELECT COUNT(*) c FROM wallets") as cur:
            total_users = (await cur.fetchone())["c"]
        async with conn.execute("SELECT COUNT(*) c FROM orders") as cur:
            total_orders = (await cur.fetchone())["c"]
        async with conn.execute("SELECT COALESCE(SUM(amount_paid),0) s FROM orders") as cur:
            total_revenue = (await cur.fetchone())["s"]
        async with conn.execute(
            "SELECT COALESCE(SUM(amount_paid),0) s FROM orders WHERE created_at >= date('now')"
        ) as cur:
            today_revenue = (await cur.fetchone())["s"]
        async with conn.execute(
            "SELECT COUNT(*) c FROM pending_payments WHERE status='pending'"
        ) as cur:
            pending_count = (await cur.fetchone())["c"]
        async with conn.execute("SELECT COALESCE(SUM(balance),0) s FROM wallets") as cur:
            total_wallet = (await cur.fetchone())["s"]
    finally:
        await conn.close()

    bot_status = "running" if _service_is_active("babaei-v2-bot.service") else "stopped"
    setup_env = env_get_all()
    try:
        setup_panels = json.loads(setup_env.get("PANELS_JSON", "[]") or "[]")
    except Exception:
        setup_panels = []
    setup_bot_ready = bool(setup_env.get("BOT_TOKEN") and setup_env.get("BOT_TOKEN") != "SETUP_REQUIRED")
    setup_support_ready = bool(setup_env.get("SUPPORT") and setup_env.get("SUPPORT") != "@SETUP_REQUIRED")
    setup_ready = setup_bot_ready and setup_support_ready and bool(setup_env.get("ADMIN_IDS")) and bool(setup_panels)

    return templates.TemplateResponse(
        "dashboard.html",
        {
            "request": request,
            "total_users": total_users,
            "total_orders": total_orders,
            "total_revenue": total_revenue,
            "today_revenue": today_revenue,
            "pending_count": pending_count,
            "total_wallet": total_wallet,
            "bot_status": bot_status,
            "setup_ready": setup_ready,
            "setup_bot_ready": setup_bot_ready,
            "setup_support_ready": setup_support_ready,
            "setup_panels_ready": bool(setup_panels),
        },
    )


@app.get("/ads", response_class=HTMLResponse)
async def ads_page(request: Request):
    if not check_session(request):
        return RedirectResponse("/login", status_code=303)
    import database as dbmod
    ads = await dbmod.list_store_ads()
    return templates.TemplateResponse("ads.html", {"request": request, "store_ads": ads})


@app.post("/ads/add")
async def ads_add(request: Request, title: str = Form(...), body: str = Form(...),
                  target_url: str = Form(...), placement: str = Form("both")):
    if not check_session(request):
        return RedirectResponse("/login", status_code=303)
    from urllib.parse import urlparse
    import database as dbmod
    title, body, target_url = title.strip(), body.strip(), target_url.strip()
    parsed = urlparse(target_url)
    if (not 1 <= len(title) <= 80 or not 1 <= len(body) <= 300
            or parsed.scheme != "https" or not parsed.hostname
            or parsed.username or parsed.password
            or placement not in {"bot", "web", "both"}):
        return RedirectResponse("/ads?err=اطلاعات تبلیغ نامعتبر است؛ لینک باید HTTPS باشد", status_code=303)
    await dbmod.create_store_ad(title, body, target_url, placement)
    return RedirectResponse("/ads?ok=تبلیغ فروشگاه ثبت شد", status_code=303)


@app.post("/ads/{ad_id}/toggle")
async def ads_toggle(ad_id: int, request: Request):
    if not check_session(request):
        return RedirectResponse("/login", status_code=303)
    import database as dbmod
    await dbmod.toggle_store_ad(ad_id)
    return RedirectResponse("/ads?ok=وضعیت تبلیغ تغییر کرد", status_code=303)


@app.post("/ads/{ad_id}/delete")
async def ads_delete(ad_id: int, request: Request):
    if not check_session(request):
        return RedirectResponse("/login", status_code=303)
    import database as dbmod
    await dbmod.delete_store_ad(ad_id)
    return RedirectResponse("/ads?ok=تبلیغ حذف شد", status_code=303)


def _service_is_active(service_name: str) -> bool:
    import subprocess
    try:
        result = subprocess.run(
            ["/usr/bin/systemctl", "is-active", "--quiet", service_name],
            timeout=5, check=False,
        )
        return result.returncode == 0
    except Exception:
        return False


def _backup_directory() -> Path:
    path = Path(DB_PATH).resolve().parent / "backups"
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        os.chmod(path, 0o700)
    except OSError:
        pass
    return path


@app.get("/backup", response_class=HTMLResponse)
async def backup_page(request: Request):
    if not check_session(request):
        return RedirectResponse("/login", status_code=303)
    backup_dir = _backup_directory()
    backups = sorted(backup_dir.glob("backup_*.sqlite3"),
                     key=lambda item: item.stat().st_mtime, reverse=True)
    items = [{"name": item.name, "size_kb": round(item.stat().st_size / 1024, 1)}
             for item in backups if item.is_file()]
    return templates.TemplateResponse("backup.html", {"request": request, "backups": items})


@app.post("/backup/create")
async def backup_create(request: Request):
    if not check_session(request):
        return RedirectResponse("/login", status_code=303)
    import sqlite3
    from datetime import datetime
    backup_dir = _backup_directory()
    ts = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    out_path = backup_dir / f"backup_{ts}.sqlite3"
    source = sqlite3.connect(DB_PATH, timeout=15)
    target = sqlite3.connect(out_path, timeout=15)
    try:
        source.backup(target)
        target.commit()
        integrity = target.execute("PRAGMA integrity_check").fetchone()[0]
        if integrity != "ok":
            raise RuntimeError("Database backup integrity check failed")
    except Exception:
        out_path.unlink(missing_ok=True)
        logger.exception("Database backup failed")
        return RedirectResponse("/backup?err=ساخت بکاپ ناموفق بود", status_code=303)
    finally:
        target.close()
        source.close()
    os.chmod(out_path, 0o600)
    return RedirectResponse("/backup?ok=بکاپ دیتابیس ساخته شد", status_code=303)


@app.get("/backup/{filename}/download")
async def backup_download(filename: str, request: Request):
    if not check_session(request):
        return RedirectResponse("/login", status_code=303)
    from fastapi.responses import FileResponse
    import re
    if not re.fullmatch(r"backup_[0-9]{8}_[0-9]{6}_[0-9]{6}\.sqlite3", filename):
        raise HTTPException(status_code=400, detail="Invalid backup filename")
    path = _backup_directory() / filename
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Backup not found")
    return FileResponse(path, filename=filename, media_type="application/vnd.sqlite3")


@app.post("/backup/{filename}/delete")
async def backup_delete(filename: str, request: Request):
    if not check_session(request):
        return RedirectResponse("/login", status_code=303)
    import re
    if not re.fullmatch(r"backup_[0-9]{8}_[0-9]{6}_[0-9]{6}\.sqlite3", filename):
        return RedirectResponse("/backup?err=نام فایل نامعتبر", status_code=303)
    path = _backup_directory() / filename
    path.unlink(missing_ok=True)
    return RedirectResponse("/backup?ok=بکاپ حذف شد", status_code=303)


@app.post("/bot/{action}")
async def bot_control(action: str, request: Request):
    if not check_session(request):
        return RedirectResponse("/login", status_code=303)
    if action not in ("start", "stop", "restart"):
        return RedirectResponse("/?err=دستور نامعتبر", status_code=303)
    if action in ("start", "restart"):
        env = env_get_all()
        try:
            configured_panels = json.loads(env.get("PANELS_JSON", "[]") or "[]")
        except Exception:
            configured_panels = []
        if (not env.get("BOT_TOKEN") or env.get("BOT_TOKEN") == "SETUP_REQUIRED"
                or not env.get("SUPPORT") or env.get("SUPPORT") == "@SETUP_REQUIRED"
                or not env.get("ADMIN_IDS") or not configured_panels):
            return RedirectResponse("/?err=ابتدا تنظیمات ربات و حداقل یک پنل اتصال را کامل کنید", status_code=303)
    import subprocess
    try:
        if action in ("start", "restart"):
            enable_bot()
        result = subprocess.run(
            ["sudo", "-n", "/usr/bin/systemctl", action, "babaei-v2-bot.service"],
            check=False, timeout=20, capture_output=True, text=True,
        )
        if result.returncode != 0:
            raise RuntimeError("service action failed")
    except Exception:
        return RedirectResponse("/?err=عملیات سرویس انجام نشد", status_code=303)
    labels = {"start": "راه‌اندازی شد", "stop": "متوقف شد", "restart": "راه‌اندازی مجدد شد"}
    return RedirectResponse(f"/?ok=بات {labels[action]}", status_code=303)


@app.get("/payments", response_class=HTMLResponse)
async def payments_page(request: Request):
    if not check_session(request):
        return RedirectResponse("/login", status_code=303)

    conn = await db()
    try:
        async with conn.execute(
            "SELECT * FROM pending_payments WHERE status='pending' ORDER BY created_at ASC"
        ) as cur:
            rows = await cur.fetchall()
    finally:
        await conn.close()

    payments = []
    for r in rows:
        meta = {}
        try:
            meta = json.loads(r["meta"] or "{}")
        except Exception:
            pass
        payments.append(
            {
                "id": r["id"],
                "telegram_id": r["telegram_id"],
                "amount": r["amount"],
                "purpose": r["purpose"],
                "meta": meta,
                "created_at": r["created_at"],
                "receipt_file_id": r["receipt_file_id"],
            }
        )

    return templates.TemplateResponse("payments.html", {"request": request, "payments": payments})


@app.get("/payments/{payment_id}/receipt")
async def payment_receipt(payment_id: int, request: Request):
    if not check_session(request):
        return RedirectResponse("/login", status_code=303)

    conn = await db()
    try:
        async with conn.execute(
            "SELECT receipt_file_id FROM pending_payments WHERE id=?", (payment_id,)
        ) as cur:
            row = await cur.fetchone()
    finally:
        await conn.close()

    if not row or not row["receipt_file_id"]:
        raise HTTPException(status_code=404, detail="Receipt not found")

    file_id = row["receipt_file_id"]

    async with httpx.AsyncClient(proxy=_telegram_proxy(), timeout=20) as client:
        get_file_resp = await client.get(
            f"https://api.telegram.org/bot{_telegram_bot_token()}/getFile",
            params={"file_id": file_id},
        )
        get_file_data = get_file_resp.json()
        if not get_file_data.get("ok"):
            raise HTTPException(status_code=502, detail="Could not fetch receipt from Telegram")

        file_path = get_file_data["result"]["file_path"]
        file_resp = await client.get(
            f"https://api.telegram.org/file/bot{_telegram_bot_token()}/{file_path}"
        )

    content_type = file_resp.headers.get("content-type", "image/jpeg")
    return Response(content=file_resp.content, media_type=content_type)


@app.post("/payments/{payment_id}/approve")
async def approve_payment(payment_id: int, request: Request):
    if not check_session(request):
        return RedirectResponse("/login", status_code=303)

    from database import add_balance as add_wallet_balance
    conn = await db()
    try:
        async with conn.execute("SELECT * FROM pending_payments WHERE id=?", (payment_id,)) as cur:
            payment = await cur.fetchone()
        if not payment:
            return RedirectResponse("/payments?err=پرداخت یافت نشد", status_code=303)
        claim = await conn.execute(
            "UPDATE pending_payments SET status='processing' WHERE id=? AND status='pending'",
            (payment_id,),
        )
        await conn.commit()
        if claim.rowcount != 1:
            return RedirectResponse("/payments?err=این پرداخت قبلاً بررسی شده", status_code=303)

        tg_id = payment["telegram_id"]
        amount = int(payment["amount"])
        purpose = payment["purpose"]
        meta = json.loads(payment["meta"] or "{}")
        panel_key = payment["panel_key"] or meta.get("panel_key") or "default"
        wallet_used = int(meta.get("wallet_used", 0))
        total = int(meta.get("total", amount + wallet_used))

        if purpose == "wallet":
            new_bal = await add_wallet_balance(tg_id, amount, "شارژ کیف پول (پنل وب)")
            await conn.execute(
                "UPDATE pending_payments SET status='approved',reviewed_at=CURRENT_TIMESTAMP WHERE id=?",
                (payment_id,),
            )
            await conn.commit()
            try:
                await send_telegram_message(
                    tg_id,
                    f"✅ پرداخت تایید شد!\n💰 {amount:,} تومان به کیف پول اضافه شد.\n💳 موجودی: {new_bal:,} تومان",
                )
                await send_log(
                    f"💳 <b>شارژ کیف پول</b>\n\n🆔 ID: <code>{tg_id}</code>\n💰 {amount:,} تومان\n💳 موجودی جدید: {new_bal:,} تومان"
                )
            except Exception:
                logger.exception("Wallet payment credited but notification failed")
            try:
                await apply_referral_bonus(conn, tg_id, amount)
            except Exception:
                logger.exception("Wallet credited but referral bonus failed")

        elif purpose == "purchase":
            gb = meta["gb"]
            service_name = meta.get("service_name", "")
            panel = get_panel(panel_key)
            duration_days = int(meta.get("duration_days", 30))
            product_id = meta.get("product_id")
            email = ""
            try:
                email, sub_id = await panel.create_client(gb=gb, days=duration_days, email=service_name)
                url = panel.sub_url(sub_id)
                safe_url = html.escape(url)
                qr_bytes = make_qr(url)
                await conn.execute(
                    "INSERT INTO orders(telegram_id, client_email, gb, amount_paid, order_type, panel_key, product_id) VALUES(?,?,?,?,?,?,?)",
                    (tg_id, email, gb, total, "new", panel_key, product_id),
                )
                await conn.commit()
            except Exception:
                await conn.rollback()
                if email:
                    try:
                        await panel.delete_client(email)
                    except Exception:
                        logger.exception("Could not clean up untracked web-panel client")
                await add_wallet_balance(tg_id, total, "بازگشت وجه - خطا در ایجاد سرویس از پنل وب")
                await conn.execute(
                    "UPDATE pending_payments SET status='rejected',reviewed_at=CURRENT_TIMESTAMP WHERE id=?",
                    (payment_id,),
                )
                await conn.commit()
                try:
                    await send_telegram_message(
                        tg_id, "❌ ایجاد سرویس انجام نشد؛ مبلغ کامل سفارش به کیف پول شما برگشت داده شد."
                    )
                except Exception:
                    pass
                return RedirectResponse("/payments?err=خطا در ایجاد سرویس؛ وجه به کیف پول برگشت", status_code=303)

            await conn.execute(
                "UPDATE pending_payments SET status='approved',reviewed_at=CURRENT_TIMESTAMP WHERE id=?",
                (payment_id,),
            )
            await conn.commit()
            try:
                await send_telegram_message(
                    tg_id,
                    f"🎉 <b>سرویس شما آماده است!</b>\n\n📦 حجم: {gb} گیگابایت\n📅 مدت: {duration_days} روز\n\n🔗 لینک اشتراک:\n<code>{safe_url}</code>",
                )
                await send_telegram_photo(tg_id, qr_bytes, caption="📱 QR Code لینک اشتراک")
                await send_log(
                    f"🛒 <b>خرید سرویس جدید (پنل وب)</b>\n\n🆔 ID: <code>{tg_id}</code>\n📧 Email: <code>{html.escape(email)}</code>\n"
                    f"📦 حجم: {gb} گیگابایت\n💰 مبلغ: {total:,} تومان\n🔗 لینک: <code>{safe_url}</code>"
                )
            except Exception:
                logger.exception("Web-panel service created but notification failed")

        elif purpose == "renew":
            email = meta["client_email"]
            gb = meta["gb"]
            panel = get_panel(panel_key)
            try:
                await panel.renew_client(email, gb)
            except Exception:
                await add_wallet_balance(tg_id, total, "بازگشت وجه - خطا در تمدید از پنل وب")
                await conn.execute(
                    "UPDATE pending_payments SET status='rejected',reviewed_at=CURRENT_TIMESTAMP WHERE id=?",
                    (payment_id,),
                )
                await conn.commit()
                try:
                    await send_telegram_message(
                        tg_id, "❌ تمدید انجام نشد؛ مبلغ کامل سفارش به کیف پول شما برگشت داده شد."
                    )
                except Exception:
                    pass
                return RedirectResponse("/payments?err=خطا در تمدید؛ وجه به کیف پول برگشت", status_code=303)

            try:
                await conn.execute(
                    "INSERT INTO orders(telegram_id, client_email, gb, amount_paid, order_type, panel_key) VALUES(?,?,?,?,?,?)",
                    (tg_id, email, gb, total, "renew", panel_key),
                )
                await clear_reminder(conn, tg_id, email, panel_key)
                await conn.commit()
            except Exception:
                logger.exception("Panel renewal succeeded but web-panel order log failed")
                for admin_id in _telegram_admin_ids():
                    try:
                        await send_telegram_message(admin_id, "⚠️ تمدید در پنل انجام شد اما ثبت سفارش در دیتابیس خطا داشت.")
                    except Exception:
                        pass
            await conn.execute(
                "UPDATE pending_payments SET status='approved',reviewed_at=CURRENT_TIMESTAMP WHERE id=?",
                (payment_id,),
            )
            await conn.commit()
            try:
                await send_telegram_message(
                    tg_id, f"✅ سرویس تمدید شد!\n📦 {gb} گیگابایت اضافه شد\n📅 ۳۰ روز به انقضا اضافه شد"
                )
                await send_log(
                    f"🔁 <b>تمدید سرویس (پنل وب)</b>\n\n🆔 ID: <code>{tg_id}</code>\n📧 Email: <code>{html.escape(email)}</code>\n"
                    f"📦 حجم اضافه: {gb} گیگابایت\n💰 مبلغ: {total:,} تومان"
                )
            except Exception:
                logger.exception("Web-panel renewal succeeded but notification failed")
        else:
            if wallet_used:
                await add_wallet_balance(tg_id, wallet_used, "آزادسازی موجودی رزروشده - نوع پرداخت نامعتبر")
            await conn.execute(
                "UPDATE pending_payments SET status='rejected',reviewed_at=CURRENT_TIMESTAMP WHERE id=?",
                (payment_id,),
            )
            await conn.commit()
            return RedirectResponse("/payments?err=نوع پرداخت پشتیبانی نمی‌شود", status_code=303)

    finally:
        await conn.close()

    return RedirectResponse("/payments?ok=پرداخت بررسی شد", status_code=303)


@app.post("/payments/{payment_id}/reject")
async def reject_payment(payment_id: int, request: Request):
    if not check_session(request):
        return RedirectResponse("/login", status_code=303)
    from database import add_balance as add_wallet_balance
    conn = await db()
    try:
        async with conn.execute("SELECT * FROM pending_payments WHERE id=?", (payment_id,)) as cur:
            payment = await cur.fetchone()
        if not payment:
            return RedirectResponse("/payments?err=پرداخت یافت نشد", status_code=303)
        claim = await conn.execute(
            "UPDATE pending_payments SET status='processing' WHERE id=? AND status='pending'",
            (payment_id,),
        )
        await conn.commit()
        if claim.rowcount != 1:
            return RedirectResponse("/payments?err=این پرداخت قبلاً بررسی شده", status_code=303)
        meta = json.loads(payment["meta"] or "{}")
        wallet_used = int(meta.get("wallet_used", 0))
        if wallet_used:
            await add_wallet_balance(payment["telegram_id"], wallet_used,
                                     "بازگشت موجودی رزروشده - رد رسید پرداخت")
        await conn.execute(
            "UPDATE pending_payments SET status='rejected',reviewed_at=CURRENT_TIMESTAMP WHERE id=?",
            (payment_id,),
        )
        await conn.commit()
        try:
            await send_telegram_message(
                payment["telegram_id"],
                "❌ پرداخت شما تایید نشد. موجودی رزروشده کیف پول (در صورت وجود) آزاد شد.\nدر صورت نیاز با پشتیبانی تماس بگیرید.",
            )
            await send_log(
                f"❌ <b>پرداخت رد شد (پنل وب)</b>\n\n🆔 ID: <code>{payment['telegram_id']}</code>\n💰 مبلغ رسید: {payment['amount']:,} تومان"
            )
        except Exception:
            logger.exception("Payment rejected but notification failed")
    finally:
        await conn.close()
    return RedirectResponse("/payments?ok=پرداخت رد شد", status_code=303)

@app.get("/settings", response_class=HTMLResponse)
async def settings_page(request: Request):
    if not check_session(request):
        return RedirectResponse("/login", status_code=303)

    conn = await db()
    try:
        prices = {
            "low": int(await get_setting(conn, "price_low", str(cfg.price_low))),
            "mid": int(await get_setting(conn, "price_mid", str(cfg.price_mid))),
            "high": int(await get_setting(conn, "price_high", str(cfg.price_high))),
            "tier1_max": int(await get_setting(conn, "price_tier1_max", str(cfg.price_tier1_max))),
            "tier2_max": int(await get_setting(conn, "price_tier2_max", str(cfg.price_tier2_max))),
        }
        referral_enabled = await get_setting(conn, "referral_enabled", "1")
        trial_enabled = await get_setting(conn, "trial_enabled", "1")
    finally:
        await conn.close()

    return templates.TemplateResponse(
        "settings.html",
        {
            "request": request,
            "prices": prices,
            "referral_enabled": referral_enabled,
            "trial_enabled": trial_enabled,
        },
    )


@app.post("/settings/prices")
async def settings_prices(
    request: Request,
    tier1: int = Form(...),
    tier2: int = Form(...),
    low: int = Form(...),
    mid: int = Form(...),
    high: int = Form(...),
):
    if not check_session(request):
        return RedirectResponse("/login", status_code=303)

    conn = await db()
    try:
        await set_setting(conn, "price_tier1_max", str(tier1))
        await set_setting(conn, "price_tier2_max", str(tier2))
        await set_setting(conn, "price_low", str(low))
        await set_setting(conn, "price_mid", str(mid))
        await set_setting(conn, "price_high", str(high))
    finally:
        await conn.close()

    return RedirectResponse("/settings?ok=قیمت‌ها ذخیره شد", status_code=303)


@app.post("/settings/toggle")
async def settings_toggle(request: Request, key: str = Form(...), value: str = Form(...)):
    if not check_session(request):
        return RedirectResponse("/login", status_code=303)

    if key not in ("referral_enabled", "trial_enabled"):
        return RedirectResponse("/settings", status_code=303)

    conn = await db()
    try:
        await set_setting(conn, key, value)
    finally:
        await conn.close()

    return RedirectResponse("/settings?ok=تنظیمات به‌روزرسانی شد", status_code=303)

def _configured_panel_options() -> list[dict]:
    try:
        raw = json.loads(os.getenv("PANELS_JSON", "[]"))
        if not isinstance(raw, list):
            return []
        return [{"key": str(item.get("key", "")), "type": str(item.get("type", ""))}
                for item in raw if isinstance(item, dict) and item.get("key")]
    except Exception:
        return []


@app.get("/products", response_class=HTMLResponse)
async def products_page(request: Request):
    if not check_session(request):
        return RedirectResponse("/login", status_code=303)
    from database import list_service_products
    products = await list_service_products()
    return templates.TemplateResponse("products.html", {
        "request": request, "products": products,
        "panel_options": _configured_panel_options(),
    })


@app.post("/products/add")
async def products_add(request: Request, name: str = Form(...), panel_key: str = Form(...),
                       traffic_gb: str = Form(...), duration_days: int = Form(...),
                       price: int = Form(...)):
    if not check_session(request):
        return RedirectResponse("/login", status_code=303)
    from database import create_service_product
    try:
        gb = float(traffic_gb)
        valid_keys = {item["key"] for item in _configured_panel_options()}
        if (not name.strip() or len(name.strip()) > 60 or panel_key not in valid_keys
                or not (0 < gb <= 10000) or not (1 <= duration_days <= 3650)
                or price < 0):
            raise ValueError
        await create_service_product(name.strip(), panel_key, gb, duration_days, price)
    except (ValueError, TypeError):
        return RedirectResponse("/products?err=اطلاعات بسته یا پنل انتخابی معتبر نیست", status_code=303)
    return RedirectResponse("/products?ok=بسته جدید ثبت شد", status_code=303)


@app.post("/products/{product_id}/delete")
async def products_delete(product_id: int, request: Request):
    if not check_session(request):
        return RedirectResponse("/login", status_code=303)
    from database import delete_service_product
    await delete_service_product(product_id)
    return RedirectResponse("/products?ok=بسته حذف شد", status_code=303)


@app.get("/settings/panel", response_class=HTMLResponse)
async def settings_panel_page(request: Request):
    if not check_session(request):
        return RedirectResponse("/login", status_code=303)

    panels = []
    config_error = None
    try:
        panel_env = env_get_all()
        raw = panel_env.get("PANELS_JSON", "[]")
        parsed = json.loads(raw)
        if not isinstance(parsed, list):
            raise ValueError("PANELS_JSON must be a JSON list")
        for item in parsed:
            if not isinstance(item, dict):
                continue
            # Never render API tokens or other credentials into the admin page.
            panels.append({
                "key": str(item.get("key", "")),
                "type": str(item.get("type", "")),
                "base_url": str(item.get("base_url", "")),
                "base_path": str(item.get("base_path", "")),
                "template_id": item.get("template_id"),
                "inbound_count": len(item.get("inbound_ids", [])),
                "has_subscription_url": bool(item.get("sub_base_url")),
            })
    except Exception:
        config_error = "پیکربندی پنل‌ها قابل خواندن نیست؛ فایل محیطی خصوصی را بررسی کنید."

    return templates.TemplateResponse(
        "settings_panel.html",
        {"request": request, "panels": panels,
         "default_panel": panel_env.get("DEFAULT_PANEL", ""),
         "config_error": config_error},
    )


@app.post("/settings/panel/save")
async def settings_panel_save(
    request: Request,
    panel_key: str = Form(...),
    panel_type: str = Form(...),
    base_url: str = Form(...),
    api_token: str = Form(""),
    base_path: str = Form(""),
    template_id: str = Form(""),
    inbound_ids: str = Form(""),
    sub_base_url: str = Form(""),
    flow: str = Form(""),
    make_default: str = Form(""),
):
    if not check_session(request):
        return RedirectResponse("/login", status_code=303)
    if not re.fullmatch(r"[a-z0-9_-]{1,16}", panel_key.strip()):
        return RedirectResponse("/settings/panel?err=کلید پنل باید انگلیسی و کوتاه باشد", status_code=303)
    try:
        env = env_get_all()
        panels = json.loads(env.get("PANELS_JSON", "[]") or "[]")
        if not isinstance(panels, list):
            raise ValueError
        if not panels and env.get("DEFAULT_PANEL") == "default" and panel_key.strip() != "default":
            return RedirectResponse("/settings/panel?err=برای بازیابی دیتابیس قدیمی، کلید اولین پنل باید default باشد", status_code=303)
        existing = next((p for p in panels if isinstance(p, dict) and p.get("key") == panel_key.strip()), None)
        token = api_token.strip() or (str(existing.get("api_token", "")) if existing else "")
        if not token:
            return RedirectResponse("/settings/panel?err=توکن API الزامی است", status_code=303)
        kind = panel_type.strip().lower()
        if kind not in {"sanaei", "nexora"}:
            return RedirectResponse("/settings/panel?err=نوع پنل نامعتبر است", status_code=303)
        item = {
            "key": panel_key.strip(), "type": kind, "base_url": base_url.strip(),
            "base_path": base_path.strip(), "api_token": token, "flow": flow.strip(),
        }
        if kind == "nexora":
            item["template_id"] = int(template_id)
        else:
            ids = [int(value.strip()) for value in inbound_ids.split(",") if value.strip()]
            item["inbound_ids"] = ids
            item["sub_base_url"] = sub_base_url.strip()
        panels = [p for p in panels if not (isinstance(p, dict) and p.get("key") == panel_key.strip())]
        panels.append(item)
        candidate_env = dict(env)
        candidate_env["PANELS_JSON"] = json.dumps(panels, ensure_ascii=False)
        candidate_env["DEFAULT_PANEL"] = panel_key.strip() if make_default == "1" or not env.get("DEFAULT_PANEL") else env["DEFAULT_PANEL"]
        from services.panel_manager import build_panel_registry
        registry = build_panel_registry(environ=candidate_env)
        await registry.close()
        env_set_many({"PANELS_JSON": candidate_env["PANELS_JSON"], "DEFAULT_PANEL": candidate_env["DEFAULT_PANEL"]})
        if (env.get("BOT_TOKEN", "") == "SETUP_REQUIRED" or not env.get("BOT_TOKEN")
                or not env.get("SUPPORT") or env.get("SUPPORT") == "@SETUP_REQUIRED"
                or not env.get("ADMIN_IDS")):
            return RedirectResponse("/settings/panel?ok=پنل ذخیره شد؛ اطلاعات ربات را در بخش بات و ادمین‌ها تکمیل کنید", status_code=303)
        if not restart_bot():
            return RedirectResponse("/settings/panel?err=تنظیمات ذخیره شد اما راه‌اندازی مجدد ربات ناموفق بود", status_code=303)
        return RedirectResponse("/settings/panel?ok=تنظیمات پنل ذخیره و ربات راه‌اندازی مجدد شد", status_code=303)
    except Exception:
        return RedirectResponse("/settings/panel?err=ذخیره تنظیمات ناموفق بود؛ مقادیر اتصال را بررسی کنید", status_code=303)


@app.post("/settings/panel/delete/{panel_key}")
async def settings_panel_delete(panel_key: str, request: Request):
    if not check_session(request):
        return RedirectResponse("/login", status_code=303)
    if not re.fullmatch(r"[a-z0-9_-]{1,16}", panel_key):
        return RedirectResponse("/settings/panel?err=کلید پنل نامعتبر است", status_code=303)
    conn = None
    try:
        env = env_get_all()
        panels = json.loads(env.get("PANELS_JSON", "[]") or "[]")
        if not isinstance(panels, list):
            raise ValueError
        if not any(isinstance(p, dict) and p.get("key") == panel_key for p in panels):
            return RedirectResponse("/settings/panel?err=پنل پیدا نشد", status_code=303)
        if len(panels) <= 1:
            return RedirectResponse("/settings/panel?err=حداقل یک پنل باید باقی بماند", status_code=303)

        # Keep historical orders, payments, trials, reminders and products attached.
        conn = await db()
        for table in ("orders", "pending_payments", "free_trials", "reminder_sent", "service_products"):
            async with conn.execute(f"SELECT COUNT(*) AS c FROM {table} WHERE panel_key=?", (panel_key,)) as cur:
                if int((await cur.fetchone())["c"] or 0):
                    return RedirectResponse("/settings/panel?err=این پنل در سوابق یا بسته‌ها استفاده شده و قابل حذف نیست", status_code=303)

        remaining = [p for p in panels if not (isinstance(p, dict) and p.get("key") == panel_key)]
        default_key = env.get("DEFAULT_PANEL", "")
        if default_key == panel_key:
            default_key = str(remaining[0]["key"])
        candidate_env = dict(env)
        candidate_env["PANELS_JSON"] = json.dumps(remaining, ensure_ascii=False)
        candidate_env["DEFAULT_PANEL"] = default_key
        from services.panel_manager import build_panel_registry
        registry = build_panel_registry(environ=candidate_env)
        await registry.close()
        env_set_many({"PANELS_JSON": candidate_env["PANELS_JSON"], "DEFAULT_PANEL": default_key})
        if (env.get("BOT_TOKEN") and env.get("BOT_TOKEN") != "SETUP_REQUIRED"
                and env.get("SUPPORT") and env.get("ADMIN_IDS")):
            if not restart_bot():
                return RedirectResponse("/settings/panel?err=پنل حذف شد اما راه‌اندازی مجدد ربات ناموفق بود", status_code=303)
        return RedirectResponse("/settings/panel?ok=پنل حذف شد", status_code=303)
    except Exception:
        return RedirectResponse("/settings/panel?err=حذف پنل ناموفق بود", status_code=303)
    finally:
        if conn is not None:
            await conn.close()


@app.post("/settings/panel/test/{panel_key}")
async def settings_panel_test(panel_key: str, request: Request):
    if not check_session(request):
        return RedirectResponse("/login", status_code=303)
    if not re.fullmatch(r"[a-z0-9_-]{1,16}", panel_key):
        return RedirectResponse("/settings/panel?err=کلید پنل نامعتبر است", status_code=303)

    registry = None
    try:
        from services.panel_manager import build_panel_registry
        env = env_get_all()
        proxy_url = env.get("PANEL_PROXY_URL", "").strip()
        if not proxy_url and env.get("PROXY_HOST") and env.get("PROXY_PORT"):
            proxy_url = f"socks5://{env['PROXY_HOST']}:{env['PROXY_PORT']}"
        registry = build_panel_registry(environ=env, proxy_url=proxy_url)
        adapter = registry.get(panel_key)
        # Use a harmless documented list/status endpoint; never create or modify clients.
        if adapter.config.name == "sanaei":
            path = f"{adapter.config.base_path.strip('/')}/panel/api/inbounds/list".lstrip("/")
            await adapter.transport.request("GET", path)
        else:
            await adapter.transport.request("GET", adapter._path("users"), params={"limit": 100, "q": "babaei_connection_check"})
        return RedirectResponse(
            f"/settings/panel?ok=اتصال پنل {panel_key} برقرار است",
            status_code=303,
        )
    except Exception:
        return RedirectResponse(
            f"/settings/panel?err=اتصال پنل {panel_key} ناموفق بود؛ آدرس، توکن و دسترسی API را بررسی کنید",
            status_code=303,
        )
    finally:
        if registry is not None:
            await registry.close()


@app.get("/settings/bot", response_class=HTMLResponse)
async def settings_bot_page(request: Request):
    if not check_session(request):
        return RedirectResponse("/login", status_code=303)
    env = env_get_all()
    style_defaults = {"MAIN": "danger", "ACTION": "danger", "SUCCESS": "success",
                      "DANGER": "danger", "NEUTRAL": "primary"}
    button_styles = {
        key: env.get("BABAIE_BUTTON_STYLE_" + key, default)
        for key, default in style_defaults.items()
    }
    return templates.TemplateResponse(
        "settings_bot.html",
        {"request": request, "bot_token_set": bool(env.get("BOT_TOKEN") and env.get("BOT_TOKEN") != "SETUP_REQUIRED"),
         "admin_ids": env.get("ADMIN_IDS", ""), "support": "" if env.get("SUPPORT") == "@SETUP_REQUIRED" else env.get("SUPPORT", ""),
         "button_styles": button_styles},
    )


@app.post("/settings/bot")
async def settings_bot_save(
    request: Request,
    bot_token: str = Form(""),
    support: str = Form(...),
    admin_ids: str = Form(...),
    style_main: str = Form("danger"),
    style_action: str = Form("danger"),
    style_success: str = Form("success"),
    style_danger: str = Form("danger"),
    style_neutral: str = Form("primary"),
):
    if not check_session(request):
        return RedirectResponse("/login", status_code=303)
    allowed_styles = {"primary", "success", "danger"}
    selected_styles = {
        "BABAIE_BUTTON_STYLE_MAIN": style_main,
        "BABAIE_BUTTON_STYLE_ACTION": style_action,
        "BABAIE_BUTTON_STYLE_SUCCESS": style_success,
        "BABAIE_BUTTON_STYLE_DANGER": style_danger,
        "BABAIE_BUTTON_STYLE_NEUTRAL": style_neutral,
    }
    if any(value not in allowed_styles for value in selected_styles.values()):
        return RedirectResponse("/settings/bot?err=رنگ انتخاب‌شده معتبر نیست", status_code=303)
    if not support.strip():
        return RedirectResponse("/settings/bot?err=راه ارتباط با پشتیبانی الزامی است", status_code=303)
    updates = {"ADMIN_IDS": admin_ids, "SUPPORT": support.strip(), **selected_styles}
    admin_ids_clean = [part.strip() for part in admin_ids.split(",") if part.strip()]
    if not admin_ids_clean or any(not part.isdigit() or int(part) <= 0 for part in admin_ids_clean):
        return RedirectResponse("/settings/bot?err=حداقل یک آیدی عددی معتبر برای ادمین وارد کنید", status_code=303)
    updates["ADMIN_IDS"] = ",".join(admin_ids_clean)
    if bot_token.strip():
        if not re.fullmatch(r"\d+:[A-Za-z0-9_-]{30,}", bot_token.strip()):
            return RedirectResponse("/settings/bot?err=فرمت توکن ربات تلگرام معتبر نیست", status_code=303)
        updates["BOT_TOKEN"] = bot_token.strip()
    env_set_many(updates)
    try:
        configured_panels = json.loads(env_get("PANELS_JSON", "[]") or "[]")
    except Exception:
        configured_panels = []
    if not configured_panels:
        return RedirectResponse("/settings/bot?ok=اطلاعات ربات ذخیره شد؛ ابتدا یک پنل اتصال اضافه کنید", status_code=303)
    if env_get("BOT_TOKEN", "") == "SETUP_REQUIRED" or not env_get("BOT_TOKEN"):
        return RedirectResponse("/settings/bot?err=توکن ربات را وارد کنید تا سرویس فعال شود", status_code=303)
    if not restart_bot():
        return RedirectResponse("/settings/bot?err=ذخیره شد اما راه‌اندازی مجدد بات انجام نشد", status_code=303)
    return RedirectResponse("/settings/bot?ok=ذخیره و ری‌استارت شد", status_code=303)

@app.get("/settings/channel", response_class=HTMLResponse)
async def settings_channel_page(request: Request):
    if not check_session(request):
        return RedirectResponse("/login", status_code=303)
    env = env_get_all()
    return templates.TemplateResponse(
        "settings_channel.html",
        {
            "request": request,
            "channel_id": env.get("REQUIRED_CHANNEL_ID", "0"),
            "channel_invite": env.get("REQUIRED_CHANNEL_INVITE", ""),
        },
    )


@app.post("/settings/channel")
async def settings_channel_save(request: Request, channel_id: str = Form(""), channel_invite: str = Form("")):
    if not check_session(request):
        return RedirectResponse("/login", status_code=303)
    channel_id = channel_id.strip()
    if channel_id and not re.fullmatch(r"-?\\d+", channel_id):
        return RedirectResponse("/settings/channel?err=آیدی کانال باید عددی باشد", status_code=303)
    env_set_many({"REQUIRED_CHANNEL_ID": channel_id or "0", "REQUIRED_CHANNEL_INVITE": channel_invite.strip()})
    restart_bot()
    return RedirectResponse("/settings/channel?ok=ذخیره شد", status_code=303)


@app.post("/settings/channel/disable")
async def settings_channel_disable(request: Request):
    if not check_session(request):
        return RedirectResponse("/login", status_code=303)
    env_set_many({"REQUIRED_CHANNEL_ID": "0", "REQUIRED_CHANNEL_INVITE": ""})
    restart_bot()
    return RedirectResponse("/settings/channel?ok=غیرفعال شد", status_code=303)

@app.get("/settings/proxy", response_class=HTMLResponse)
async def settings_proxy_page(request: Request):
    if not check_session(request):
        return RedirectResponse("/login", status_code=303)
    env = env_get_all()
    return templates.TemplateResponse(
        "settings_proxy.html",
        {"request": request, "proxy_host": env.get("PROXY_HOST", ""), "proxy_port": env.get("PROXY_PORT", "")},
    )


@app.post("/settings/proxy")
async def settings_proxy_save(request: Request, proxy_host: str = Form(""), proxy_port: str = Form("")):
    if not check_session(request):
        return RedirectResponse("/login", status_code=303)
    env_set_many({"PROXY_HOST": proxy_host, "PROXY_PORT": proxy_port})
    restart_bot()
    return RedirectResponse("/settings/proxy?ok=ذخیره و ری‌استارت شد", status_code=303)


@app.post("/settings/proxy/disable")
async def settings_proxy_disable(request: Request):
    if not check_session(request):
        return RedirectResponse("/login", status_code=303)
    env_set_many({"PROXY_HOST": "", "PROXY_PORT": ""})
    restart_bot()
    return RedirectResponse("/settings/proxy?ok=غیرفعال شد", status_code=303)

@app.get("/settings/log", response_class=HTMLResponse)
async def settings_log_page(request: Request):
    if not check_session(request):
        return RedirectResponse("/login", status_code=303)
    env = env_get_all()
    return templates.TemplateResponse(
        "settings_log.html", {"request": request, "log_channel_id": env.get("LOG_CHANNEL_ID", "0")}
    )


@app.post("/settings/log")
async def settings_log_save(request: Request, log_channel_id: str = Form("")):
    if not check_session(request):
        return RedirectResponse("/login", status_code=303)
    env_set_many({"LOG_CHANNEL_ID": log_channel_id or "0"})
    restart_bot()
    return RedirectResponse("/settings/log?ok=ذخیره و ری‌استارت شد", status_code=303)


@app.post("/settings/log/disable")
async def settings_log_disable(request: Request):
    if not check_session(request):
        return RedirectResponse("/login", status_code=303)
    env_set_many({"LOG_CHANNEL_ID": "0"})
    restart_bot()
    return RedirectResponse("/settings/log?ok=غیرفعال شد", status_code=303)

@app.get("/settings/reminder", response_class=HTMLResponse)
async def settings_reminder_page(request: Request):
    if not check_session(request):
        return RedirectResponse("/login", status_code=303)
    env = env_get_all()
    return templates.TemplateResponse(
        "settings_reminder.html",
        {
            "request": request,
            "reminder_enabled": env.get("REMINDER_ENABLED", "n"),
            "gb_threshold": env.get("REMINDER_GB_THRESHOLD", "3"),
            "days_threshold": env.get("REMINDER_DAYS_THRESHOLD", "3"),
        },
    )


@app.post("/settings/reminder")
async def settings_reminder_save(request: Request, gb_threshold: str = Form(...), days_threshold: str = Form(...)):
    if not check_session(request):
        return RedirectResponse("/login", status_code=303)
    env_set_many({"REMINDER_GB_THRESHOLD": gb_threshold, "REMINDER_DAYS_THRESHOLD": days_threshold})
    restart_bot()
    return RedirectResponse("/settings/reminder?ok=ذخیره و ری‌استارت شد", status_code=303)


@app.post("/settings/reminder/toggle")
async def settings_reminder_toggle(request: Request, enabled: str = Form(...)):
    if not check_session(request):
        return RedirectResponse("/login", status_code=303)
    env_set_many({"REMINDER_ENABLED": enabled})
    restart_bot()
    return RedirectResponse("/settings/reminder?ok=وضعیت تغییر کرد", status_code=303)

def _parse_cards_raw(raw: str) -> list[dict]:
    items = []
    for entry in raw.split(","):
        entry = entry.strip()
        if not entry:
            continue
        parts = entry.split(":", 1)
        items.append({"number": parts[0].strip(), "name": parts[1].strip() if len(parts) > 1 else ""})
    return items


@app.get("/settings/cards", response_class=HTMLResponse)
async def settings_cards_page(request: Request):
    if not check_session(request):
        return RedirectResponse("/login", status_code=303)
    env = env_get_all()
    cards = _parse_cards_raw(env.get("CARDS", ""))
    return templates.TemplateResponse("settings_cards.html", {"request": request, "cards": cards})


@app.post("/settings/cards/add")
async def settings_cards_add(request: Request, number: str = Form(...), name: str = Form(...)):
    if not check_session(request):
        return RedirectResponse("/login", status_code=303)
    env = env_get_all()
    cards = _parse_cards_raw(env.get("CARDS", ""))
    cards.append({"number": number.strip(), "name": name.strip()})
    raw = ",".join(f"{c['number']}:{c['name']}" for c in cards)
    env_set_many({"CARDS": raw})
    restart_bot()
    return RedirectResponse("/settings/cards?ok=کارت اضافه شد", status_code=303)


@app.post("/settings/cards/remove")
async def settings_cards_remove(request: Request, index: int = Form(...)):
    if not check_session(request):
        return RedirectResponse("/login", status_code=303)
    env = env_get_all()
    cards = _parse_cards_raw(env.get("CARDS", ""))
    if 0 <= index < len(cards):
        cards.pop(index)
    raw = ",".join(f"{c['number']}:{c['name']}" for c in cards)
    env_set_many({"CARDS": raw})
    restart_bot()
    return RedirectResponse("/settings/cards?ok=کارت حذف شد", status_code=303)

@app.get("/codes", response_class=HTMLResponse)
async def codes_page(request: Request):
    if not check_session(request):
        return RedirectResponse("/login", status_code=303)

    conn = await db()
    try:
        async with conn.execute("SELECT * FROM discount_codes ORDER BY id DESC") as cur:
            rows = await cur.fetchall()
    finally:
        await conn.close()

    codes = [dict(r) for r in rows]
    return templates.TemplateResponse("codes.html", {"request": request, "codes": codes})


@app.post("/codes/add")
async def codes_add(
    request: Request,
    code: str = Form(...),
    percent: int = Form(...),
    max_uses: int = Form(...),
):
    if not check_session(request):
        return RedirectResponse("/login", status_code=303)

    conn = await db()
    try:
        try:
            await conn.execute(
                "INSERT INTO discount_codes(code, percent, max_uses) VALUES(?,?,?)",
                (code.strip().upper(), percent, max_uses),
            )
            await conn.commit()
        except aiosqlite.IntegrityError:
            return RedirectResponse(
                f"/codes?err=کد {code.strip().upper()} از قبل وجود دارد", status_code=303
            )
    finally:
        await conn.close()

    return RedirectResponse("/codes?ok=کد تخفیف ساخته شد", status_code=303)


@app.post("/codes/{code}/delete")
async def codes_delete(code: str, request: Request):
    if not check_session(request):
        return RedirectResponse("/login", status_code=303)

    conn = await db()
    try:
        await conn.execute("DELETE FROM discount_codes WHERE code=?", (code.strip().upper(),))
        await conn.commit()
    finally:
        await conn.close()

    return RedirectResponse("/codes?ok=کد حذف شد", status_code=303)

@app.get("/broadcast", response_class=HTMLResponse)
async def broadcast_page(request: Request):
    if not check_session(request):
        return RedirectResponse("/login", status_code=303)

    conn = await db()
    try:
        async with conn.execute("SELECT COUNT(*) c FROM wallets") as cur:
            user_count = (await cur.fetchone())["c"]
    finally:
        await conn.close()

    return templates.TemplateResponse(
        "broadcast.html", {"request": request, "user_count": user_count, "result": None}
    )


@app.post("/broadcast/send", response_class=HTMLResponse)
async def broadcast_send(request: Request, message: str = Form(...)):
    if not check_session(request):
        return RedirectResponse("/login", status_code=303)

    conn = await db()
    try:
        async with conn.execute("SELECT telegram_id FROM wallets") as cur:
            rows = await cur.fetchall()
        user_ids = [r["telegram_id"] for r in rows]
    finally:
        await conn.close()

    sent, failed = 0, 0
    for uid in user_ids:
        ok = await send_telegram_message(uid, message)
        if ok:
            sent += 1
        else:
            failed += 1
        await asyncio.sleep(0.05)

    return templates.TemplateResponse(
        "broadcast.html",
        {
            "request": request,
            "user_count": len(user_ids),
            "result": {"sent": sent, "failed": failed},
        },
    )
