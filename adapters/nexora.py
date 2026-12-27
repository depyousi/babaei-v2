"""Nexora adapter, based on the project's current Nexora API client."""
from __future__ import annotations
import random
import string
import time
import uuid
from typing import Optional
from .base import DAY_MS, GB, PanelAdapter, PanelConfig, PanelError, Transport


class NexoraAdapter(PanelAdapter):
    def _path(self, endpoint: str) -> str:
        return f"{self.config.base_path.strip('/')}/api/v1/{endpoint.lstrip('/')}"

    async def _find_user(self, name: str) -> Optional[dict]:
        data = await self.transport.request("GET", self._path("users"),
                                            params={"limit": 100, "q": name})
        items = data.get("items", []) if isinstance(data, dict) else []
        return next((u for u in items if u.get("name") == name), None)

    def _normalize(self, user: dict) -> dict:
        sub_id, sub_url = user.get("subId") or "", user.get("subUrl") or ""
        if sub_url and not str(sub_url).startswith("https://"):
            raise PanelError("Nexora returned a non-HTTPS subscription URL")
        if sub_id and sub_url:
            self._sub_urls[sub_id] = sub_url
        config = user.get("config") or {}
        return {"id": user.get("id"), "email": user.get("name", ""),
                "subId": sub_id, "subUrl": sub_url, "flow": config.get("flow", ""),
                "totalGB": int(user.get("volume") or 0),
                "usedTraffic": int(user.get("up") or 0) + int(user.get("down") or 0),
                "expiryTime": int(user.get("expiry") or 0) * 1000,
                "enable": user.get("enable", True)}

    async def get_client(self, email: str) -> Optional[dict]:
        user = await self._find_user(email)
        return self._normalize(user) if user else None

    async def create_client(self, gb: float, days: int, email: str = "",
                            inbound_ids=None, flow=None) -> tuple[str, str]:
        if not email:
            for _ in range(10):
                candidate = "u" + "".join(random.choices(string.ascii_lowercase + string.digits, k=12))
                if not await self.get_client(candidate):
                    email = candidate
                    break
            if not email:
                raise PanelError("Could not generate a unique client name")
        if await self.get_client(email):
            raise PanelError("A client with this name already exists")
        sub_id = self.new_sub_id()
        payload = {"name": email, "enable": True, "volume": int(gb * GB),
                   "expiry": int(time.time()) + int(days) * 86400,
                   "allTemplates": False,
                   "templateIds": [self.config.template_id] if self.config.template_id is not None else [],
                   "subId": sub_id}
        user = await self.transport.request("POST", self._path("users"), json=payload,
                                            headers={"Idempotency-Key": str(uuid.uuid4())})
        normalized = self._normalize(user)
        if not normalized["subUrl"]:
            # The API may have created the client even when it omitted the URL.
            # Best-effort cleanup prevents an orphaned, untracked subscription.
            try:
                await self.delete_client(email)
            except Exception:
                pass
            raise PanelError("Nexora did not return a subscription URL for the new client")
        return email, normalized["subId"]

    async def add_client(self, email: str, sub_id: str, traffic_bytes: int,
                         expire_ms: int, inbound_ids=None, flow=None) -> None:
        payload = {"name": email, "enable": True, "volume": int(traffic_bytes),
                   "expiry": int(expire_ms / 1000), "allTemplates": False,
                   "templateIds": [self.config.template_id] if self.config.template_id is not None else [],
                   "subId": sub_id}
        result = await self.transport.request("POST", self._path("users"), json=payload,
                                              headers={"Idempotency-Key": str(uuid.uuid4())})
        self._normalize(result)

    async def update_client(self, email: str, sub_id: str, traffic_bytes: int,
                            expire_ms: int, client_id=None, flow=None) -> None:
        user = await self.get_client(email)
        if not user:
            raise PanelError("Client not found")
        result = await self.transport.request("PUT", self._path(f"users/{user['id']}"),
                    json={"subId": sub_id, "volume": int(traffic_bytes),
                          "expiry": int(expire_ms / 1000), "enable": True})
        self._normalize(result)

    async def renew_client(self, email: str, add_gb: int) -> None:
        user = await self.get_client(email)
        if not user:
            raise PanelError("Client not found")
        result = await self.transport.request("POST", self._path(f"users/renew/{user['id']}"),
                    json={"days": 30, "traffic": int(float(add_gb) * GB)},
                    headers={"Idempotency-Key": str(uuid.uuid4())})
        if isinstance(result, dict):
            self._normalize(result)

    async def change_link(self, email: str) -> str:
        user = await self.get_client(email)
        if not user:
            raise PanelError("Client not found")
        new_sub_id = self.new_sub_id()
        result = await self.transport.request("PATCH", self._path(f"users/{user['id']}"),
                    json={"subId": new_sub_id},
                    headers={"Idempotency-Key": str(uuid.uuid4())})
        normalized = self._normalize(result)
        if not normalized["subUrl"]:
            raise PanelError("Nexora did not return the updated subscription URL")
        return normalized["subId"]

    async def delete_client(self, email: str) -> None:
        user = await self.get_client(email)
        if user:
            await self.transport.request("DELETE", self._path(f"users/{user['id']}"))

    def sub_url(self, sub_id: str) -> str:
        url = self._sub_urls.get(sub_id)
        if not url:
            raise PanelError("Subscription URL is not available; fetch the client first")
        return url
