"""Application-level panel registry construction from private environment config."""
from __future__ import annotations
import json
import os
import re
import ipaddress
from urllib.parse import urlparse
from adapters import AiohttpTransport, PanelConfig, PanelError, PanelRegistry, create_adapter


def build_panel_registry(environ=None, proxy_url: str = "") -> PanelRegistry:
    env = os.environ if environ is None else environ
    raw = env.get("PANELS_JSON", "").strip()
    if not raw:
        raise PanelError("No panels are configured. Complete panel setup first.")
    try:
        entries = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise PanelError("Panel configuration is not valid JSON") from exc
    if not isinstance(entries, list) or not entries:
        raise PanelError("At least one panel must be configured")

    adapters = {}
    for item in entries:
        if not isinstance(item, dict):
            raise PanelError("Each panel configuration must be an object")
        key = str(item.get("key", "")).strip()
        kind = str(item.get("type", "")).strip().lower()
        base_url = str(item.get("base_url", "")).strip()
        token = str(item.get("api_token", ""))
        if (not re.fullmatch(r"[a-z0-9_-]{1,16}", key)
                or not base_url or not token or kind not in {"sanaei", "nexora"}):
            raise PanelError("Each panel needs a short unique key, supported type, base URL and API token")
        parsed_url = urlparse(base_url)
        if (parsed_url.scheme not in {"http", "https"} or not parsed_url.hostname
                or parsed_url.username or parsed_url.password or parsed_url.query or parsed_url.fragment):
            raise PanelError("Panel base URL must be a clean HTTP(S) URL without embedded credentials or query data")
        if parsed_url.scheme == "http":
            host = parsed_url.hostname.lower()
            try:
                private_host = ipaddress.ip_address(host).is_private or ipaddress.ip_address(host).is_loopback
            except ValueError:
                private_host = host == "localhost"
            if not private_host:
                raise PanelError("Public panel URLs must use HTTPS")
        if parsed_url.scheme == "http":
            host = parsed_url.hostname.lower()
            is_private = host == "localhost"
            try:
                is_private = is_private or ipaddress.ip_address(host).is_private or ipaddress.ip_address(host).is_loopback
            except ValueError:
                pass
            if not is_private:
                raise PanelError("Public panel URLs must use HTTPS to protect API tokens")
        if kind == "nexora" and item.get("template_id") is None:
            raise PanelError("Each Nexora panel needs a template ID")
        if kind == "sanaei":
            if not item.get("inbound_ids"):
                raise PanelError("Each Sanaei panel needs at least one inbound ID")
            try:
                if any(int(value) <= 0 for value in item.get("inbound_ids", [])):
                    raise ValueError
            except (TypeError, ValueError):
                raise PanelError("Sanaei inbound IDs must be positive integers")
            sub_url = urlparse(str(item.get("sub_base_url", "")))
            if (sub_url.scheme != "https" or not sub_url.hostname or sub_url.username
                    or sub_url.password or sub_url.query or sub_url.fragment):
                raise PanelError("Sanaei subscription base URL must use HTTPS without embedded credentials")
        if key in adapters:
            raise PanelError("Panel keys must be unique")
        base_path = str(item.get("base_path", "")).strip()
        if any(part == ".." for part in base_path.split("/")) or any(ch in base_path for ch in "?#\\") or any(ch.isspace() for ch in base_path):
            raise PanelError("Panel base path contains unsupported characters")
        timeout = int(item.get("timeout_seconds", 30))
        if not 3 <= timeout <= 120:
            raise PanelError("Panel timeout must be between 3 and 120 seconds")
        config = PanelConfig(
            name=kind,
            base_url=base_url,
            api_token=token,
            base_path=base_path,
            sub_base_url=str(item.get("sub_base_url", "")),
            template_id=int(item["template_id"]) if item.get("template_id") is not None else None,
            inbound_ids=tuple(int(x) for x in item.get("inbound_ids", [])),
            flow=str(item.get("flow", "")),
            timeout_seconds=timeout,
        )
        transport = AiohttpTransport(base_url, token, config.timeout_seconds, proxy_url)
        adapters[key] = create_adapter(config, transport)

    default = env.get("DEFAULT_PANEL", "").strip() or None
    if default is None and len(adapters) == 1:
        default = next(iter(adapters))
    if default is not None and default not in adapters:
        raise PanelError("DEFAULT_PANEL does not match a configured panel key")
    return PanelRegistry(adapters, default=default)
