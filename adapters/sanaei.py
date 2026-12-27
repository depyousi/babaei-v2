"""Sanaei / 3x-ui adapter, based on the project's archived Sanaei client."""
from __future__ import annotations
import time
import uuid
import random
import string
from typing import Optional
from urllib.parse import quote
from .base import DAY_MS, GB, PanelAdapter, PanelConfig, PanelError, Transport


class SanaeiAdapter(PanelAdapter):
    def __init__(self, config: PanelConfig, transport: Transport) -> None:
        super().__init__(config, transport)
        self._panel_path = config.base_path.rstrip("/")

    def _path(self, endpoint: str) -> str:
        return f"{self._panel_path}/panel/api/clients/{endpoint}".lstrip("/")

    def _default_inbounds(self, inbound_ids=None):
        ids = inbound_ids if inbound_ids is not None else self.config.inbound_ids
        if not ids:
            raise PanelError("No inbound is configured for this Sanaei panel")
        return [int(item) for item in ids]

    async def get_client(self, email: str) -> Optional[dict]:
        data = await self.transport.request("GET", self._path(f"get/{quote(email, safe='')}"))
        obj = data.get("obj") if isinstance(data, dict) else None
        if not isinstance(obj, dict) or not obj:
            return None
        # Older 3x-ui builds wrapped client details in obj.client; current builds
        # return the client fields directly with traffic nested under obj.traffic.
        client = obj.get("client") if isinstance(obj.get("client"), dict) else obj
        traffic = obj.get("traffic") if isinstance(obj.get("traffic"), dict) else {}
        used = obj.get("usedTraffic")
        if used is None:
            used = int(traffic.get("up", 0) or 0) + int(traffic.get("down", 0) or 0)
        return {
            "id": client.get("id", ""),
            "email": client.get("email", email),
            "subId": client.get("subId", ""),
            "flow": client.get("flow", ""),
            "totalGB": int(client.get("totalGB", client.get("total", 0)) or 0),
            "usedTraffic": int(used or 0),
            "expiryTime": int(client.get("expiryTime", 0) or 0),
            "enable": client.get("enable", True),
        }

    async def add_client(self, email: str, sub_id: str, traffic_bytes: int,
                         expire_ms: int, inbound_ids=None, flow=None) -> None:
        payload = {"client": {"email": email, "subId": sub_id,
                    "flow": self.config.flow if flow is None else flow,
                    "totalGB": int(traffic_bytes), "expiryTime": int(expire_ms),
                    "tgId": 0, "limitIp": 0, "enable": True},
                   "inboundIds": self._default_inbounds(inbound_ids)}
        await self.transport.request("POST", self._path("add"), json=payload)

    async def update_client(self, email: str, sub_id: str, traffic_bytes: int,
                            expire_ms: int, client_id=None, flow=None) -> None:
        payload = {"email": email, "subId": sub_id,
                   "flow": self.config.flow if flow is None else flow,
                   "totalGB": int(traffic_bytes), "expiryTime": int(expire_ms),
                   "tgId": 0, "limitIp": 0, "enable": True}
        if client_id:
            payload["id"] = str(client_id)
        await self.transport.request("POST", self._path(f"update/{quote(email, safe='')}"), json=payload)

    async def delete_client(self, email: str) -> None:
        await self.transport.request("POST", self._path(f"del/{quote(email, safe='')}"))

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
        expire_ms = int(time.time() * 1000) + int(days) * DAY_MS
        await self.add_client(email, sub_id, int(gb * GB), expire_ms, inbound_ids, flow)
        return email, sub_id

    async def renew_client(self, email: str, add_gb: int) -> None:
        client = await self.get_client(email)
        if not client:
            raise PanelError("Client not found")
        new_expiry = int(time.time() * 1000) + 30 * DAY_MS
        await self.update_client(email, client["subId"],
                                 int(client["totalGB"]) + int(add_gb) * GB,
                                 new_expiry, client.get("id"), client.get("flow", ""))

    async def change_link(self, email: str) -> str:
        client = await self.get_client(email)
        if not client:
            raise PanelError("Client not found")
        sub_id = self.new_sub_id()
        await self.update_client(email, sub_id, client["totalGB"],
                                 client["expiryTime"], client.get("id"), client.get("flow", ""))
        return sub_id

    def sub_url(self, sub_id: str) -> str:
        if not self.config.sub_base_url:
            raise PanelError("Subscription base URL is not configured")
        return f"{self.config.sub_base_url.rstrip('/')}/{sub_id}"
