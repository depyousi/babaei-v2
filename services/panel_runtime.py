"""Lazy runtime access to named panel adapters."""
from __future__ import annotations
from adapters.base import PanelError
from services.panel_manager import build_panel_registry

_registry = None


def registry():
    global _registry
    if _registry is None:
        import os
        proxy_url = os.getenv("PANEL_PROXY_URL", "").strip()
        if not proxy_url:
            proxy_host = os.getenv("PROXY_HOST", "").strip()
            proxy_port = os.getenv("PROXY_PORT", "").strip()
            if proxy_host and proxy_port:
                proxy_url = f"socks5://{proxy_host}:{proxy_port}"
        _registry = build_panel_registry(proxy_url=proxy_url)
    return _registry


def get_panel(panel_key: str | None = None):
    return registry().get(panel_key)


def default_panel_key() -> str:
    key = registry().default
    if not key:
        raise PanelError("No default panel is configured")
    return key


async def close_panels() -> None:
    global _registry
    if _registry is not None:
        await _registry.close()
        _registry = None
