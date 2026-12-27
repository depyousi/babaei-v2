#!/usr/bin/env python3
"""Minimal terminal setup: only web administrator credentials are requested."""
from __future__ import annotations

import argparse
import getpass
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from utils.passwords import hash_password


def ask(label: str, *, secret: bool = False, required: bool = False) -> str:
    while True:
        value = (getpass.getpass if secret else input)(f"{label}: ").strip()
        if required and not value:
            print("This field is required.")
            continue
        return value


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
    parser.add_argument("--legacy-db", action="store_true")
    parser.add_argument("--github-repo", default="depyousi/babaei-v2")
    parser.add_argument("--public-host", required=True)
    args = parser.parse_args()

    print("\n🐑 Babaei — ساخت حساب مدیر پنل\n--------------------------------")
    admin_user = ask("نام کاربری مدیر پنل", required=True)
    while True:
        password = ask("رمز عبور مدیر پنل (حداقل ۱۲ کاراکتر)", secret=True, required=True)
        confirmation = ask("تکرار رمز عبور", secret=True, required=True)
        if password != confirmation:
            print("رمزهای عبور یکسان نیستند.")
            continue
        try:
            password_hash = hash_password(password)
            break
        except ValueError as exc:
            print(exc)

    env_path = Path(args.env_output).resolve()
    values = {
        # The bot remains stopped until the owner completes the web setup.
        "BOT_TOKEN": "SETUP_REQUIRED",
        "SUPPORT": "@SETUP_REQUIRED",
        "ADMIN_IDS": "",
        "PANELS_JSON": "[]",
        "DEFAULT_PANEL": "default" if args.legacy_db else "",
        "PANEL_ADMIN_USER": admin_user,
        "PANEL_ADMIN_PASSWORD_HASH": password_hash,
        "DB_PATH": str(Path(args.db_path).resolve()),
        "BABAIE_ENV_FILE": str(env_path),
        "CARDS": "",
        "REQUIRED_CHANNEL_ID": "0",
        "REQUIRED_CHANNEL_INVITE": "",
        "LOG_CHANNEL_ID": "0",
        "PANEL_PROXY_URL": "",
        "PROXY_HOST": "",
        "PROXY_PORT": "",
        "OWNER_CENTER_URL": "",
        "OWNER_CENTER_TOKEN": "",
        "OWNER_CENTER_INSTALLATION_ROLE": "customer",
        "OWNER_CENTER_ADS_ENABLED": "0",
        "BABAIE_BUTTON_STYLE_MAIN": "danger",
        "BABAIE_BUTTON_STYLE_ACTION": "danger",
        "BABAIE_BUTTON_STYLE_SUCCESS": "success",
        "BABAIE_BUTTON_STYLE_DANGER": "danger",
        "BABAIE_BUTTON_STYLE_NEUTRAL": "primary",
    }
    write_env(env_path, values)
    print(f"\nحساب مدیر ساخته شد. تنظیمات ربات را پس از ورود به پنل وب تکمیل کنید.")
    print(f"Private configuration: {env_path}")


if __name__ == "__main__":
    main()
