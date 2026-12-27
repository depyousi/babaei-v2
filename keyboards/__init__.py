import os

from aiogram.types import (
    InlineKeyboardMarkup, InlineKeyboardButton,
    ReplyKeyboardMarkup, KeyboardButton,
)
from aiogram.utils.keyboard import InlineKeyboardBuilder


_ALLOWED_STYLES = {"primary", "success", "danger"}


def _style(group: str) -> str:
    """Return a Telegram-supported button style, configurable per installation."""
    value = os.getenv(f"BABAIE_BUTTON_STYLE_{group.upper()}", "").strip().lower()
    return value if value in _ALLOWED_STYLES else {
        "main": "primary", "action": "primary", "success": "success",
        "danger": "danger", "neutral": "primary",
    }.get(group, "primary")


def main_menu() -> ReplyKeyboardMarkup:
    style = _style("main")
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="🛒 خرید سرویس", style=style), KeyboardButton(text="🎁 تست رایگان", style=style)],
            [KeyboardButton(text="📋 سرویس های من", style=style), KeyboardButton(text="💳 کیف پول", style=style)],
            [KeyboardButton(text="💎 تعرفه ها", style=style), KeyboardButton(text="🆘 پشتیبانی", style=style)],
            [KeyboardButton(text="🔗 لینک دعوت", style=style), KeyboardButton(text="📚 آموزش اتصال", style=style)],
        ],
        resize_keyboard=True,
    )


def channel_kb(invite: str) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.row(InlineKeyboardButton(text="📢 عضویت در کانال", url=invite, style=_style("action")))
    b.row(InlineKeyboardButton(text="✅ تایید عضویت", callback_data="check_member", style=_style("success")))
    return b.as_markup()


def wallet_kb() -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.row(InlineKeyboardButton(text="➕ افزایش موجودی", callback_data="wallet_topup", style=_style("success")))
    b.row(InlineKeyboardButton(text="🔙 بازگشت", callback_data="back_main", style=_style("neutral")))
    return b.as_markup()


def paid_kb() -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.row(InlineKeyboardButton(text="✅ پرداخت کردم", callback_data="paid", style=_style("success")))
    b.row(InlineKeyboardButton(text="🔙 بازگشت", callback_data="back_main", style=_style("neutral")))
    return b.as_markup()


def back_kb() -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.row(InlineKeyboardButton(text="🔙 بازگشت", callback_data="back_main", style=_style("neutral")))
    return b.as_markup()


def confirm_buy_kb() -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.row(
        InlineKeyboardButton(text="✅ تایید", callback_data="buy_confirm", style=_style("success")),
        InlineKeyboardButton(text="❌ انصراف", callback_data="back_main", style=_style("danger")),
    )
    return b.as_markup()


def confirm_renew_kb() -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.row(
        InlineKeyboardButton(text="✅ تایید تمدید", callback_data="renew_confirm", style=_style("success")),
        InlineKeyboardButton(text="❌ انصراف", callback_data="back_main", style=_style("danger")),
    )
    return b.as_markup()


def admin_payment_kb(pid: int) -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.row(
        InlineKeyboardButton(text="✅ تایید پرداخت", callback_data=f"ap:{pid}", style=_style("success")),
        InlineKeyboardButton(text="❌ عدم تایید", callback_data=f"rp:{pid}", style=_style("danger")),
    )
    return b.as_markup()


def service_kb(email: str, panel_key: str = "default") -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.row(InlineKeyboardButton(text="🔄 تغییر لینک اتصال", callback_data=f"chlink:{panel_key}:{email}", style=_style("action")))
    b.row(InlineKeyboardButton(text="🔁 تمدید سرویس", callback_data=f"renew:{panel_key}:{email}", style=_style("success")))
    b.row(InlineKeyboardButton(text="🔙 بازگشت به لیست", callback_data="my_services", style=_style("neutral")))
    return b.as_markup()


def confirm_chlink_kb(email: str, panel_key: str = "default") -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.row(
        InlineKeyboardButton(text="✅ تایید تغییر", callback_data=f"chlink_ok:{panel_key}:{email}", style=_style("success")),
        InlineKeyboardButton(text="❌ انصراف", callback_data=f"view:{panel_key}:{email}", style=_style("danger")),
    )
    return b.as_markup()


def tutorial_os_kb() -> InlineKeyboardMarkup:
    b = InlineKeyboardBuilder()
    b.row(InlineKeyboardButton(text="🤖 اندروید", callback_data="tutorial:android", style=_style("action")))
    b.row(InlineKeyboardButton(text="🍎 iOS / iPhone", callback_data="tutorial:ios", style=_style("action")))
    b.row(InlineKeyboardButton(text="🪟 ویندوز", callback_data="tutorial:windows", style=_style("action")))
    b.row(InlineKeyboardButton(text="🍏 مک", callback_data="tutorial:mac", style=_style("action")))
    b.row(InlineKeyboardButton(text="🔙 بازگشت", callback_data="back_main", style=_style("neutral")))
    return b.as_markup()
