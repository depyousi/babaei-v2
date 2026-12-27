"""Shared contracts and transport primitives for VPN panel adapters.

This module intentionally contains no application secrets and performs no network
requests until an adapter method is explicitly called.
"""
from __future__ import annotations

import asyncio
import json
import time
import uuid
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Mapping, Optional, Protocol

GB = 1024 ** 3
DAY_MS = 86_400_000


class PanelError(RuntimeError):
    """Safe, user-displayable panel integration error."""


@dataclass(frozen=True)
class PanelConfig:
    name: str
    base_url: str = field(repr=False)
    api_token: str = field(repr=False)
    base_path: str = ""
    sub_base_url: str = ""
    template_id: Optional[int] = None
    inbound_ids: tuple[int, ...] = ()
    flow: str = ""
    timeout_seconds: int = 30


class Transport(Protocol):
    async def request(self, method: str, path: str, **kwargs: Any) -> Any: ...
    async def close(self) -> None: ...


class AiohttpTransport:
    """Small async HTTP transport. TLS verification stays enabled by default."""

    def __init__(self, base_url: str, token: str, timeout_seconds: int = 30,
                 proxy_url: str = "") -> None:
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.timeout_seconds = timeout_seconds
        self.proxy_url = proxy_url or None
        self._session = None

    async def _get_session(self):
        if self._session is None or self._session.closed:
            import aiohttp
            timeout = aiohttp.ClientTimeout(total=self.timeout_seconds)
            connector = None
            request_proxy = self.proxy_url
            if self.proxy_url and self.proxy_url.lower().startswith(("socks4://", "socks5://", "socks5h://")):
                from aiohttp_socks import ProxyConnector
                connector = ProxyConnector.from_url(self.proxy_url)
                request_proxy = None
            self._request_proxy = request_proxy
            self._session = aiohttp.ClientSession(
                headers={"Authorization": f"Bearer {self.token}",
                         "Content-Type": "application/json"},
                timeout=timeout, connector=connector,
            )
        return self._session

    async def request(self, method: str, path: str, **kwargs: Any) -> Any:
        session = await self._get_session()
        url = self.base_url + "/" + path.lstrip("/")
        verb = method.upper()
        headers = kwargs.get("headers") or {}
        safe_to_retry = (verb in {"GET", "PUT", "PATCH", "DELETE"}
                         or (verb == "POST" and bool(headers.get("Idempotency-Key"))))
        attempts = 3 if safe_to_retry else 1
        for attempt in range(attempts):
            try:
                async with session.request(verb, url,
                                           proxy=getattr(self, "_request_proxy", self.proxy_url),
                                           **kwargs) as response:
                    raw = await response.text()
                    try:
                        payload = json.loads(raw) if raw else {}
                    except json.JSONDecodeError:
                        payload = raw
                    if response.status >= 500 and attempt + 1 < attempts:
                        await asyncio.sleep(0.5 * (2 ** attempt))
                        continue
                    if response.status >= 400:
                        # Do not echo server response bodies: they may contain private data.
                        raise PanelError(f"{verb} request failed (HTTP {response.status})")
                    if isinstance(payload, dict) and payload.get("success") is False:
                        raise PanelError("Panel rejected the request")
                    return payload
            except PanelError:
                raise
            except asyncio.TimeoutError as exc:
                if attempt + 1 < attempts:
                    await asyncio.sleep(0.5 * (2 ** attempt))
                    continue
                raise PanelError("Panel request timed out") from exc
            except Exception as exc:
                if attempt + 1 < attempts:
                    await asyncio.sleep(0.5 * (2 ** attempt))
                    continue
                # Exception text can include URLs or proxy details; keep it out of UI/logs.
                raise PanelError("Could not connect to panel") from exc
        raise PanelError("Panel request failed")

    async def close(self) -> None:
        if self._session is not None and not self._session.closed:
            await self._session.close()


class PanelAdapter(ABC):
    def __init__(self, config: PanelConfig, transport: Transport) -> None:
        self.config = config
        self.transport = transport
        self._sub_urls: dict[str, str] = {}

    async def close(self) -> None:
        await self.transport.close()

    @staticmethod
    def new_sub_id() -> str:
        return uuid.uuid4().hex

    @staticmethod
    def bytes_to_gb(value: int | float | None) -> float:
        return round(int(value or 0) / GB, 2)

    @staticmethod
    def remaining_days(expire_ms: int | None) -> int:
        if not expire_ms:
            return 0
        return max(0, (int(expire_ms) - int(time.time() * 1000)) // DAY_MS)

    @staticmethod
    def expire_date(expire_ms: int | None) -> str:
        if not expire_ms:
            return "نامحدود"
        return datetime.fromtimestamp(int(expire_ms) / 1000,
                                      tz=timezone.utc).strftime("%Y-%m-%d")

    @abstractmethod
    async def get_client(self, email: str) -> Optional[dict]: ...

    @abstractmethod
    async def create_client(self, gb: float, days: int, email: str = "",
                            inbound_ids: Optional[list[int]] = None,
                            flow: Optional[str] = None) -> tuple[str, str]: ...

    @abstractmethod
    async def add_client(self, email: str, sub_id: str, traffic_bytes: int,
                         expire_ms: int, inbound_ids=None, flow=None) -> None: ...

    @abstractmethod
    async def update_client(self, email: str, sub_id: str, traffic_bytes: int,
                            expire_ms: int, client_id=None, flow=None) -> None: ...

    @abstractmethod
    async def delete_client(self, email: str) -> None: ...

    @abstractmethod
    async def renew_client(self, email: str, add_gb: int) -> None: ...

    @abstractmethod
    async def change_link(self, email: str) -> str: ...

    @abstractmethod
    def sub_url(self, sub_id: str) -> str: ...
