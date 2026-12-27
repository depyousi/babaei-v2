"""Store-side aggregate telemetry sender. No customer identifiers are selected or transmitted."""
from __future__ import annotations
import asyncio
import json
import logging
import os
from datetime import datetime, timezone
from pathlib import Path

import aiosqlite
import httpx

logger = logging.getLogger(__name__)


def _version() -> str:
    try:
        return (Path(__file__).resolve().parents[1] / "VERSION").read_text().strip()[:40]
    except OSError:
        return "unknown"


async def collect_aggregate_metrics(db_path: str) -> dict:
    async with aiosqlite.connect(db_path, timeout=15) as db:
        async with db.execute("SELECT COUNT(*) FROM users") as cur:
            total_users = (await cur.fetchone())[0]
        async with db.execute("SELECT COUNT(*) FROM orders") as cur:
            total_orders = (await cur.fetchone())[0]
        async with db.execute("SELECT COALESCE(SUM(amount_paid),0) FROM orders") as cur:
            total_revenue = (await cur.fetchone())[0]
        async with db.execute("SELECT COUNT(*) FROM pending_payments WHERE status='pending'") as cur:
            pending_payments = (await cur.fetchone())[0]

    panel_types = {"sanaei": 0, "nexora": 0}
    try:
        entries = json.loads(os.getenv("PANELS_JSON", "[]"))
        for entry in entries:
            kind = entry.get("type")
            if kind in panel_types:
                panel_types[kind] += 1
    except (ValueError, TypeError, AttributeError):
        pass

    return {
        "collected_at": datetime.now(timezone.utc).isoformat(),
        "version": _version(),
        "total_users": int(total_users),
        "total_orders": int(total_orders),
        "total_revenue": int(total_revenue),
        "pending_payments": int(pending_payments),
        "sanaei_panels": panel_types["sanaei"],
        "nexora_panels": panel_types["nexora"],
    }


async def send_aggregate_telemetry(db_path: str) -> bool:
    url = os.getenv("OWNER_CENTER_URL", "").strip().rstrip("/")
    token = os.getenv("OWNER_CENTER_TOKEN", "").strip()
    if not url or not token:
        return False
    if not url.startswith("https://"):
        logger.warning("Owner Center telemetry skipped: HTTPS URL is required")
        return False
    payload = await collect_aggregate_metrics(db_path)
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            response = await client.post(url + "/api/v1/telemetry", json=payload,
                                         headers={"Authorization": f"Bearer {token}"})
            response.raise_for_status()
        return True
    except Exception:
        logger.warning("Owner Center aggregate telemetry delivery failed")
        return False




async def sync_global_ads(db_path: str) -> bool:
    """Fetch only public ad copy/links from Owner Center and replace the local cache."""
    url = os.getenv("OWNER_CENTER_URL", "").strip().rstrip("/")
    token = os.getenv("OWNER_CENTER_TOKEN", "").strip()
    if not url or not token or not url.startswith("https://"):
        return False
    try:
        async with httpx.AsyncClient(timeout=15) as client:
            response = await client.get(url + "/api/v1/ads",
                                        headers={"Authorization": f"Bearer {token}"})
            response.raise_for_status()
            payload = response.json()
        ads = payload.get("ads") if isinstance(payload, dict) else None
        if not isinstance(ads, list):
            return False
        normalized = []
        for ad in ads:
            if not isinstance(ad, dict):
                continue
            target_url = str(ad.get("target_url", ""))
            from urllib.parse import urlparse
            parsed_url = urlparse(target_url)
            placement = str(ad.get("placement", "both"))
            try:
                remote_id = int(ad["id"])
            except (KeyError, TypeError, ValueError):
                continue
            if (parsed_url.scheme != "https" or not parsed_url.hostname or parsed_url.username
                    or parsed_url.password or placement not in {"bot", "web", "both"}
                    or not 1 <= len(str(ad.get("title", ""))) <= 80
                    or not 1 <= len(str(ad.get("body", ""))) <= 300):
                continue
            normalized.append((remote_id, str(ad["title"]), str(ad["body"]), target_url, placement))
        async with aiosqlite.connect(db_path, timeout=15) as db:
            await db.execute("DELETE FROM global_ads_cache")
            if normalized:
                await db.executemany(
                    "INSERT INTO global_ads_cache(remote_id,title,body,target_url,placement,enabled) VALUES(?,?,?,?,?,1)",
                    normalized,
                )
            await db.commit()
        return True
    except Exception:
        logger.warning("Owner Center global ad sync failed")
        return False


async def telemetry_loop(db_path: str, interval_seconds: int = 6 * 60 * 60) -> None:
    while True:
        try:
            await send_aggregate_telemetry(db_path)
            owner_install = (
                os.getenv("OWNER_CENTER_INSTALLATION_ROLE", "customer").strip().lower() == "owner"
                and os.getenv("OWNER_CENTER_ADS_ENABLED", "0").strip() == "1"
            )
            if owner_install:
                await sync_global_ads(db_path)
        except Exception:
            logger.warning("Owner Center telemetry delivery failed")
        await asyncio.sleep(interval_seconds)
