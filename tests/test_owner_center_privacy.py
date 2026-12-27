import unittest
import hashlib
import secrets
import sqlite3
import tempfile
from pathlib import Path
from fastapi.testclient import TestClient
from datetime import datetime, timezone
from pydantic import ValidationError
from owner_center.schemas import TelemetryPayload
from owner_center import app as owner_app_module


class OwnerCenterPrivacyTests(unittest.TestCase):
    def valid_payload(self):
        return {
            "collected_at": datetime.now(timezone.utc),
            "version": "0.1.0-dev",
            "total_users": 120,
            "total_orders": 340,
            "total_revenue": 9000000,
            "pending_payments": 4,
            "sanaei_panels": 1,
            "nexora_panels": 2,
        }

    def test_accepts_only_aggregate_fields(self):
        payload = TelemetryPayload.model_validate(self.valid_payload())
        self.assertEqual(payload.total_users, 120)
        self.assertEqual(set(payload.model_dump().keys()), {
            "collected_at", "version", "total_users", "total_orders",
            "total_revenue", "pending_payments", "sanaei_panels", "nexora_panels",
        })

    def test_rejects_customer_identifiers_and_secrets(self):
        forbidden = ["telegram_id", "username", "email", "subscription_url",
                     "vpn_config", "bot_token", "message", "payment_card"]
        for key in forbidden:
            with self.subTest(key=key):
                payload = self.valid_payload()
                payload[key] = "must-not-be-accepted"
                with self.assertRaises(ValidationError):
                    TelemetryPayload.model_validate(payload)

    def test_api_authenticates_store_and_returns_only_aggregate_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            owner_app_module.DB_PATH = Path(tmp) / "owner.sqlite3"
            owner_app_module.ADMIN_TOKEN = "owner-admin-test-token"
            owner_app_module._init_db()
            store_token = secrets.token_urlsafe(48)
            conn = sqlite3.connect(owner_app_module.DB_PATH)
            try:
                conn.execute(
                    "INSERT INTO stores(store_key,display_name,token_hash) VALUES(?,?,?)",
                    ("store-test", "Test Store", hashlib.sha256(store_token.encode()).hexdigest()),
                )
                conn.execute(
                    "INSERT INTO global_ads(title,body,target_url,placement,enabled) VALUES(?,?,?,?,1)",
                    ("Owner offer", "Public ad copy", "https://example.com", "both"),
                )
                conn.commit()
            finally:
                conn.close()
            with TestClient(owner_app_module.app) as client:
                response = client.post("/api/v1/telemetry", json={
                    "collected_at": datetime.now(timezone.utc).isoformat(),
                    "version": "0.1.0-dev", "total_users": 8, "total_orders": 12,
                    "total_revenue": 5000, "pending_payments": 1,
                    "sanaei_panels": 1, "nexora_panels": 0,
                }, headers={"Authorization": f"Bearer {store_token}"})
                self.assertEqual(response.status_code, 200)
                ads = client.get("/api/v1/ads", headers={"Authorization": f"Bearer {store_token}"})
                self.assertEqual(ads.status_code, 200)
                self.assertEqual(ads.json()["ads"][0]["title"], "Owner offer")
                summary = client.get("/admin/summary", headers={
                    "Authorization": "Bearer owner-admin-test-token"})
                self.assertEqual(summary.status_code, 200)
                store = summary.json()["stores"][0]
                self.assertEqual(store["total_users"], 8)
                self.assertEqual(store["total_orders"], 12)
                self.assertNotIn("telegram_id", store)
                self.assertNotIn("subscription_url", store)
                unauth_payload = self.valid_payload()
                unauth_payload["collected_at"] = unauth_payload["collected_at"].isoformat()
                self.assertEqual(client.post("/api/v1/telemetry", json=unauth_payload).status_code, 401)

    def test_owner_center_has_no_remote_command_or_customer_export_routes(self):
        paths = {route.path for route in owner_app_module.app.routes}
        self.assertIn("/api/v1/telemetry", paths)
        self.assertIn("/admin/summary", paths)
        self.assertIn("/api/v1/ads", paths)
        self.assertIn("/admin", paths)
        self.assertNotIn("/admin/execute", paths)
        self.assertNotIn("/admin/customers", paths)
        self.assertNotIn("/admin/update", paths)


if __name__ == "__main__":
    unittest.main()
