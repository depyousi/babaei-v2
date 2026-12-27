#!/usr/bin/env python3
"""Interactive first-install configuration writer; secrets never echo to terminal."""
from __future__ import annotations
import argparse
import getpass
import ipaddress
import json
import os
import re
import sys
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from utils.passwords import hash_password


def ask(label: str, *, secret: bool = False, default: str = "", required: bool = False) -> str:
    suffix = f" [{default}]" if default else ""
    while True:
        raw = getpass.getpass(f"{label}{suffix}: ") if secret else input(f"{label}{suffix}: ")
        value = raw.strip() or default
        if required and not value:
            print("This field is required.")
            continue
        return value


def valid_url(value: str) -> bool:
    parsed = urlparse(value)
    if (parsed.scheme not in {"http", "https"} or not parsed.hostname
            or parsed.username or parsed.password or parsed.query or parsed.fragment):
        return False
    if parsed.scheme == "https":
        return True
    host = parsed.hostname.lower()
    if host == "localhost":
        return True
    try:
        address = ipaddress.ip_address(host)
        return address.is_private or address.is_loopback
    except ValueError:
        return False


def parse_ids(value: str) -> list[int]:
    try:
        items = [int(part.strip()) for part in value.split(",") if part.strip()]
    except ValueError as exc:
        raise ValueError("IDs must be comma-separated integers") from exc
    if not items or any(item <= 0 for item in items):
        raise ValueError("At least one positive ID is required")
    return items


def write_env(path: Path, values: dict[str, str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as stream:
        stream.write("# Babaei private installation settings. Do not commit this file.\n")
        for key, value in values.items():
            stream.write(f"{key}={json.dumps(str(value), ensure_ascii=False)}\n")
    os.chmod(path, 0o600)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--env-output", required=True)
    parser.add_argument("--db-path", required=True)
    parser.add_argument("--legacy-db", action="store_true", help="require key default for old single-panel data")
    parser.add_argument("--github-repo", default="", help="GitHub owner/repository slug")
    parser.add_argument("--public-host", default="", help="Public domain or IPv4")
    args = parser.parse_args()

    print("\nBabaei first-time setup\n-----------------------")
    bot_token = ask("Telegram bot token", secret=True, required=True)
    support = ask("Support username/link", required=True)
    admin_ids_raw = ask("Telegram admin numeric IDs (comma-separated)", required=True)
    admin_ids = parse_ids(admin_ids_raw)

    panels = []
    while True:
        print("\nAdd a panel connection")
        key = ask("Panel key (1-16 lowercase letters/numbers/_/-)", required=True)
        if not re.fullmatch(r"[a-z0-9_-]{1,16}", key):
            print("Invalid panel key.")
            continue
        if args.legacy_db and not panels and key != "default":
            print("For legacy data, the existing panel must use key 'default'.")
            continue
        if any(p["key"] == key for p in panels):
            print("Panel key already exists.")
            continue
        kind = ask("Panel type (sanaei/nexora)", default="nexora").lower()
        if kind not in {"sanaei", "nexora"}:
            print("Unsupported panel type.")
            continue
        base_url = ask("Panel base URL (https://...)", required=True).rstrip("/")
        if not valid_url(base_url):
            print("Enter a valid http:// or https:// URL.")
            continue
        base_path = ask("Panel base path (optional, e.g. /random-path)").strip().strip("/")
        api_token = ask("Panel API token", secret=True, required=True)
        item = {"key": key, "type": kind, "base_url": base_url,
                "base_path": base_path, "api_token": api_token}
        if kind == "nexora":
            template = ask("Nexora template ID", required=True)
            if not template.isdigit() or int(template) <= 0:
                print("Template ID must be a positive integer.")
                continue
            item["template_id"] = int(template)
        else:
            inbound_raw = ask("Sanaei inbound IDs (comma-separated)", required=True)
            try:
                item["inbound_ids"] = parse_ids(inbound_raw)
            except ValueError as exc:
                print(exc)
                continue
            item["flow"] = ask("Sanaei client flow (optional)")
            item["sub_base_url"] = ask("Subscription base URL", required=True).rstrip("/")
            if urlparse(item["sub_base_url"]).scheme != "https" or not valid_url(item["sub_base_url"]):
                print("Subscription base URL must use HTTPS.")
                continue
        panels.append(item)
        if ask("Add another panel? (y/N)", default="n").lower() not in {"y", "yes"}:
            break

    if args.legacy_db:
        if "default" not in {p["key"] for p in panels}:
            raise SystemExit("Legacy database migration requires a panel with key 'default'")
        default_panel = "default"
    elif len(panels) == 1:
        default_panel = panels[0]["key"]
    else:
        keys = ", ".join(p["key"] for p in panels)
        default_panel = ask(f"Default panel key ({keys})", required=True)
        if default_panel not in {p["key"] for p in panels}:
            raise SystemExit("Default panel key does not exist")

    print("\nWeb administrator")
    admin_user = ask("Web admin username", required=True)
    while True:
        password = ask("Web admin password (minimum 12 characters)", secret=True, required=True)
        confirm = ask("Repeat web admin password", secret=True, required=True)
        if password != confirm:
            print("Passwords do not match.")
            continue
        try:
            password_hash = hash_password(password)
            break
        except ValueError as exc:
            print(exc)

    github_repo = args.github_repo.strip() or ask("GitHub repository (owner/name)", required=True)
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", github_repo):
        raise SystemExit("GitHub repository must be in owner/name format")
    public_host = args.public_host.strip() or ask("Public domain or IPv4", required=True)

    cards = ask("Payment cards as NUMBER:NAME, comma-separated (optional)")
    required_channel = ask("Required Telegram channel ID (optional, 0 disables)", default="0")
    required_invite = ask("Required channel invite link (optional)")
    log_channel = ask("Log channel ID (optional, 0 disables)", default="0")
    if not required_channel.lstrip("-").isdigit() or not log_channel.lstrip("-").isdigit():
        raise SystemExit("Telegram channel IDs must be integers")
    proxy_url = ask("Panel proxy URL (optional, e.g. socks5://127.0.0.1:1080)")
    if proxy_url and urlparse(proxy_url).scheme not in {"http", "https", "socks4", "socks5", "socks5h"}:
        raise SystemExit("Unsupported proxy URL scheme")
    owner_url = ask("Owner Center HTTPS URL (optional)").rstrip("/")
    owner_token = ""
    if owner_url:
        parsed_owner = urlparse(owner_url)
        if (parsed_owner.scheme != "https" or not parsed_owner.netloc
                or parsed_owner.username or parsed_owner.password or parsed_owner.query or parsed_owner.fragment):
            raise SystemExit("Owner Center URL must use HTTPS")
        owner_token = ask("Owner Center store token", secret=True, required=True)

    env_path = Path(args.env_output).resolve()
    values = {
        "BOT_TOKEN": bot_token,
        "SUPPORT": support,
        "ADMIN_IDS": ",".join(str(x) for x in admin_ids),
        "PANELS_JSON": json.dumps(panels, ensure_ascii=False, separators=(",", ":")),
        "DEFAULT_PANEL": default_panel,
        "PANEL_ADMIN_USER": admin_user,
        "PANEL_ADMIN_PASSWORD_HASH": password_hash,
        "DB_PATH": str(Path(args.db_path).resolve()),
        "BABAIE_ENV_FILE": str(env_path),
        "CARDS": cards,
        "REQUIRED_CHANNEL_ID": required_channel,
        "REQUIRED_CHANNEL_INVITE": required_invite,
        "LOG_CHANNEL_ID": log_channel,
        "PANEL_PROXY_URL": proxy_url,
        "OWNER_CENTER_URL": owner_url,
        "OWNER_CENTER_TOKEN": owner_token,
    }
    write_env(env_path, values)
    print(f"\nPrivate configuration written to: {env_path}")
    print("Secrets were not printed. Keep this file private and out of Git.")


if __name__ == "__main__":
    main()
