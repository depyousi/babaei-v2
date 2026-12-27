from __future__ import annotations
import logging
import html
from aiogram import Router, F
from aiogram.fsm.context import FSMContext
from aiogram.types import Message, BufferedInputFile
import database as db
from config import cfg
from keyboards import main_menu
from utils.log_channel import log_trial
from services.panel_runtime import get_panel, default_panel_key
from utils.qr import make_qr

router = Router()
logger = logging.getLogger(__name__)


@router.message(F.text == "🎁 تست رایگان")
async def free_trial(message: Message, state: FSMContext) -> None:
    await state.clear()
    tg_id = message.from_user.id

    trial_enabled = await db.get_setting("trial_enabled", "1")
    if trial_enabled != "1":
        await message.answer("❌ تست رایگان در حال حاضر غیرفعال است.", reply_markup=main_menu())
        return

    panel_key = default_panel_key()
    panel = get_panel(panel_key)
    if not await db.claim_free_trial(tg_id, panel_key):
        await message.answer(
            "⚠️ شما قبلاً از تست رایگان استفاده کرده‌اید یا درخواست قبلی در حال ساخت است.\nهر کاربر فقط یک بار می‌تواند تست رایگان دریافت کند.",
            reply_markup=main_menu(),
        )
        return

    email = ""
    completed = False
    try:
        await message.answer("⏳ در حال ساخت سرویس تست رایگان...")
        email, sub_id = await panel.create_client(gb=cfg.trial_gb, days=cfg.trial_days)
        try:
            url = panel.sub_url(sub_id)
            qr = make_qr(url)
            if not await db.complete_free_trial(tg_id, email, panel_key):
                raise RuntimeError("Could not finalize free trial reservation")
            completed = True
        except Exception:
            try:
                await panel.delete_client(email)
            except Exception:
                logger.exception("Could not clean up failed trial client")
            await db.release_free_trial(tg_id, panel_key)
            raise

        safe_url = html.escape(url)
        try:
            await message.answer(
                f"🎁 <b>سرویس تست رایگان ببعی آماده است!</b>\n\n"
                f"📦 حجم: {cfg.trial_gb} گیگابایت\n"
                f"📅 مدت: {cfg.trial_days} روز\n"
                f"🔗 پروتکل: VLESS Reality\n\n"
                f"🔗 لینک اشتراک:\n<code>{safe_url}</code>",
                parse_mode="HTML", reply_markup=main_menu(),
            )
            await message.answer_photo(
                BufferedInputFile(qr, filename="qr.png"),
                caption="📱 QR Code لینک اشتراک تست رایگان",
            )
            u = message.from_user
            await log_trial(message.bot, u.id, u.username or "", email, url)
        except Exception:
            logger.exception("Trial created but user notification failed")
    except Exception:
        logger.exception("Trial creation failed")
        if not completed:
            await db.release_free_trial(tg_id, panel_key)
        try:
            await message.answer("❌ خطا در ایجاد سرویس تست. لطفاً بعداً دوباره امتحان کنید.", reply_markup=main_menu())
        except Exception:
            pass
