from __future__ import annotations
import html
import logging
from urllib.parse import urlparse
from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton
import database as db

logger = logging.getLogger(__name__)


async def send_advertisements(bot, telegram_id: int, placement: str = "bot") -> None:
    """Show a small number of active store/owner ads without sharing user data."""
    try:
        ads = await db.get_active_ads(placement, limit=2)
    except Exception:
        logger.warning("Could not load advertisements")
        return
    for ad in ads:
        url = str(ad.get("target_url", ""))
        parsed = urlparse(url)
        if parsed.scheme != "https" or not parsed.hostname:
            continue
        source_label = "تبلیغ مالک ببعی" if ad.get("source") == "owner" else "تبلیغ فروشگاه"
        title = html.escape(str(ad.get("title", "")))
        body = html.escape(str(ad.get("body", "")))
        keyboard = InlineKeyboardMarkup(inline_keyboard=[[
            InlineKeyboardButton(text="مشاهده تبلیغ", url=url)
        ]])
        try:
            await bot.send_message(
                telegram_id,
                f"📣 <b>{source_label}</b>\n\n<b>{title}</b>\n{body}",
                parse_mode="HTML",
                reply_markup=keyboard,
                disable_web_page_preview=True,
            )
        except Exception:
            logger.warning("Advertisement delivery failed")
