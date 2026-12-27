from __future__ import annotations
import os
from pathlib import Path
from dataclasses import dataclass, field
from typing import List, Tuple
from dotenv import load_dotenv

load_dotenv()


def _database_path() -> str:
    raw = Path(os.getenv("DB_PATH", "data/babaei.sqlite3")).expanduser()
    if not raw.is_absolute():
        raw = Path(__file__).resolve().parent / raw
    return str(raw.resolve())


def _int_list(raw: str) -> List[int]:
    return [int(x.strip()) for x in raw.split(",") if x.strip().lstrip("-").isdigit()]


def _env_int(name: str, default: int = 0) -> int:
    """Read an integer environment value without crashing app startup."""
    raw = os.getenv(name, str(default)).strip()
    try:
        return int(raw)
    except (TypeError, ValueError):
        import logging
        logging.getLogger(__name__).warning(
            "Invalid integer in %s; using default %s", name, default
        )
        return default


def _parse_cards(raw: str) -> List[Tuple[str, str]]:
    """Parse optional payment cards in NUMBER:NAME, NUMBER:NAME format."""
    cards: List[Tuple[str, str]] = []
    for item in raw.split(","):
        item = item.strip()
        if not item:
            continue
        number, separator, name = item.partition(":")
        number = number.strip()
        name = name.strip() if separator else ""
        if number:
            cards.append((number, name))
    return cards


@dataclass
class Config:
    bot_token: str = field(default_factory=lambda: os.environ["BOT_TOKEN"])
    support: str = field(default_factory=lambda: os.environ["SUPPORT"])
    admin_ids: List[int] = field(default_factory=lambda: _int_list(os.getenv("ADMIN_IDS", "")))

    required_channel_id: int = field(default_factory=lambda: _env_int("REQUIRED_CHANNEL_ID", 0))
    required_channel_invite: str = field(default_factory=lambda: os.getenv("REQUIRED_CHANNEL_INVITE", ""))

    proxy_host: str = field(default_factory=lambda: os.getenv("PROXY_HOST", "").strip())
    proxy_port: str = field(default_factory=lambda: os.getenv("PROXY_PORT", "").strip())

    @property
    def proxy_enabled(self) -> bool:
        return bool(self.proxy_host and self.proxy_port)

    cards: List[Tuple[str, str]] = field(default_factory=lambda: _parse_cards(os.getenv("CARDS", "")))
    card_number: str = field(default_factory=lambda: os.getenv("CARD_NUMBER", ""))

    log_channel_id: int = field(default_factory=lambda: _env_int("LOG_CHANNEL_ID", 0))
    db_path: str = field(default_factory=_database_path)

    price_low: int = 8000
    price_mid: int = 7500
    price_high: int = 7000
    price_tier1_max: int = 20
    price_tier2_max: int = 60

    trial_gb: float = 0.5
    trial_days: int = 1

    def cards_text(self) -> str:
        if self.cards:
            lines = []
            for number, name in self.cards:
                if name:
                    lines.append(f"<code>{number}</code>\n به نام: {name}")
                else:
                    lines.append(f"<code>{number}</code>")
            return "\n\n".join(lines)
        return f"<code>{self.card_number or 'XXXX-XXXX-XXXX-XXXX'}</code>"


cfg = Config()
