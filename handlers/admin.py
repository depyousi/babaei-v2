from __future__ import annotations
import json
import logging
from aiogram import Router, F
from aiogram.filters import Filter
from aiogram.types import CallbackQuery, BufferedInputFile
from config import cfg
import database as db
from keyboards import main_menu, admin_payment_kb
from utils.log_channel import log_purchase, log_renew, log_wallet_charge, log_payment_rejected, log_referral_bonus
from services.panel_runtime import get_panel
from utils.qr import make_qr

router = Router()
logger = logging.getLogger(__name__)


class IsAdmin(Filter):
    async def __call__(self, cb: CallbackQuery) -> bool:
        return cb.from_user.id in cfg.admin_ids


router.callback_query.filter(IsAdmin())


@router.callback_query(F.data.startswith("ap:"))
async def approve_payment(cb: CallbackQuery) -> None:
    pid = int(cb.data.split(":")[1])
    payment = await db.get_pending_payment(pid)
    if not payment:
        await cb.answer("پرداخت یافت نشد!", show_alert=True)
        return
    if not await db.claim_pending_payment(pid):
        await cb.answer("این پرداخت قبلاً در حال بررسی یا بررسی شده است.", show_alert=True)
        return

    tg_id = payment["telegram_id"]
    amount = int(payment["amount"])
    purpose = payment["purpose"]
    meta = json.loads(payment["meta"] or "{}")
    panel_key = payment["panel_key"] or meta.get("panel_key") or "default"
    wallet_used = int(meta.get("wallet_used", 0))
    total = int(meta.get("total", amount + wallet_used))
    provisioned = False
    credited = False

    try:
        if purpose == "wallet":
            new_bal = await db.add_balance(tg_id, amount, "شارژ کیف پول")
            credited = True
            await db.update_payment_status(pid, "approved")
            try:
                await cb.bot.send_message(
                    tg_id,
                    f"✅ پرداخت تایید شد!\n💰 {amount:,} تومان به کیف پول اضافه شد.\n💳 موجودی: {new_bal:,} تومان",
                    reply_markup=main_menu(),
                )
            except Exception:
                logger.exception("Wallet payment credited but user notification failed")

        elif purpose == "purchase":
            await _deliver_service(
                cb.bot, tg_id, meta["gb"], total, "new", meta.get("service_name", ""),
                panel_key, int(meta.get("duration_days", 30)), meta.get("product_id"),
            )
            provisioned = True
            await db.update_payment_status(pid, "approved")

        elif purpose == "renew":
            email, gb = meta["client_email"], meta["gb"]
            panel = get_panel(panel_key)
            try:
                await panel.renew_client(email, gb)
                provisioned = True
            except Exception:
                # The customer paid the shortfall and had wallet funds reserved; return
                # the full order value to the wallet if the panel did not renew.
                await db.add_balance(tg_id, total, "بازگشت وجه - خطا در تمدید سرویس")
                await db.update_payment_status(pid, "rejected")
                await cb.bot.send_message(
                    tg_id, "❌ تمدید انجام نشد؛ مبلغ پرداختی و موجودی رزروشده به کیف پول برگشت داده شد.",
                    reply_markup=main_menu(),
                )
                await cb.answer("تمدید انجام نشد؛ وجه به کیف پول برگشت.", show_alert=True)
                return

            # The panel has renewed successfully. Do not refund if only the local
            # order log or notification fails after this point.
            try:
                await db.create_order(tg_id, email, gb, total, "renew", panel_key)
                await db.clear_reminder(tg_id, email, panel_key)
            except Exception:
                logger.exception("Panel renewal succeeded but local order logging failed")
                for admin_id in cfg.admin_ids:
                    try:
                        await cb.bot.send_message(admin_id, "⚠️ تمدید در پنل انجام شد اما ثبت سفارش در دیتابیس خطا داشت.")
                    except Exception:
                        pass
            await db.update_payment_status(pid, "approved")
            try:
                await cb.bot.send_message(
                    tg_id,
                    f"✅ سرویس تمدید شد!\n📦 {gb} گیگابایت اضافه شد\n📅 ۳۰ روز به انقضا اضافه شد",
                    reply_markup=main_menu(),
                )
                user = await cb.bot.get_chat(tg_id)
                await log_renew(cb.bot, tg_id, getattr(user, "username", "") or "", email, gb, total)
            except Exception:
                logger.exception("Renewal succeeded but notification failed")

        else:
            raise ValueError("Unsupported payment purpose")

        await cb.answer("✅ تایید شد")
        try:
            await cb.message.edit_caption(
                (cb.message.caption or "") + "\n\n✅ <b>تایید شد</b>", parse_mode="HTML"
            )
        except Exception:
            pass

    except Exception:
        logger.exception("Payment approval failed")
        # For purchases the provisioning helper cleans up any untracked client.
        # Return the full combined value (wallet reservation + receipt amount).
        if provisioned or credited:
            await db.update_payment_status(pid, "approved")
            try:
                await cb.bot.send_message(
                    tg_id, "✅ عملیات در پنل انجام شد؛ اگر پیام جزئیات را دریافت نکردید با پشتیبانی تماس بگیرید.",
                    reply_markup=main_menu(),
                )
            except Exception:
                pass
        else:
            if purpose in {"purchase", "renew"}:
                try:
                    await db.add_balance(tg_id, total, "بازگشت وجه - خطا در انجام سفارش")
                except Exception:
                    logger.exception("Could not refund failed order")
            elif wallet_used:
                try:
                    await db.add_balance(tg_id, wallet_used, "آزادسازی موجودی رزروشده")
                except Exception:
                    logger.exception("Could not release reserved wallet funds")
            await db.update_payment_status(pid, "rejected")
            try:
                await cb.bot.send_message(
                    tg_id, "❌ عملیات انجام نشد. مبلغ پرداختی و موجودی رزروشده به کیف پول شما برگشت داده شد.",
                    reply_markup=main_menu(),
                )
            except Exception:
                pass
        await cb.answer("خطا در انجام عملیات", show_alert=True)


@router.callback_query(F.data.startswith("rp:"))
async def reject_payment(cb: CallbackQuery) -> None:
    pid = int(cb.data.split(":")[1])
    payment = await db.get_pending_payment(pid)
    if not payment:
        await cb.answer("پرداخت یافت نشد!", show_alert=True)
        return
    if not await db.claim_pending_payment(pid):
        await cb.answer("این پرداخت قبلاً در حال بررسی یا بررسی شده است.", show_alert=True)
        return

    meta = json.loads(payment["meta"] or "{}")
    wallet_used = int(meta.get("wallet_used", 0))
    if wallet_used:
        await db.add_balance(payment["telegram_id"], wallet_used,
                             "بازگشت موجودی رزروشده - رد رسید پرداخت")
    await db.update_payment_status(pid, "rejected")
    await cb.bot.send_message(
        payment["telegram_id"],
        "❌ پرداخت شما تایید نشد. موجودی رزروشده کیف پول (در صورت وجود) آزاد شد.\nدر صورت نیاز با پشتیبانی تماس بگیرید.",
        reply_markup=main_menu(),
    )
    user = await cb.bot.get_chat(payment["telegram_id"])
    await log_payment_rejected(cb.bot, payment["telegram_id"], getattr(user, "username", "") or "", payment["amount"])
    await cb.answer("❌ رد شد")
    try:
        await cb.message.edit_caption(
            (cb.message.caption or "") + "\n\n❌ <b>رد شد</b>", parse_mode="HTML"
        )
    except Exception:
        pass


async def _deliver_service(bot, tg_id: int, gb: float, amount_paid: int, order_type: str,
                           service_name: str = "", panel_key: str = "default",
                           duration_days: int = 30, product_id: int | None = None) -> None:
    panel = get_panel(panel_key)
    email, sub_id = await panel.create_client(gb=gb, days=duration_days, email=service_name)
    try:
        url = panel.sub_url(sub_id)
        import html
        safe_url = html.escape(url)
        qr = make_qr(url)
        await db.create_order(tg_id, email, gb, amount_paid, order_type, panel_key, product_id)
    except Exception:
        # Do not leave an untracked client behind if URL generation or DB persistence fails.
        try:
            await panel.delete_client(email)
        except Exception:
            logger.exception("Could not clean up an untracked client after delivery failure")
        raise

    try:
        await bot.send_message(
            tg_id,
            f"🎉 <b>سرویس شما آماده است!</b>\n\n"
            f"📦 حجم: {gb} گیگابایت\n"
            f"📅 مدت: {duration_days} روز\n\n"
            f"🔗 لینک اشتراک:\n<code>{safe_url}</code>",
            parse_mode="HTML",
            reply_markup=main_menu(),
        )
        await bot.send_photo(
            tg_id,
            BufferedInputFile(qr, filename="qr.png"),
            caption="📱 QR Code لینک اشتراک",
        )
    except Exception:
        # The service and order already exist; notification failure must not trigger a refund.
        logger.exception("Service created but user notification failed")

    try:
        user = await bot.get_chat(tg_id)
        await log_purchase(bot, tg_id, getattr(user, "username", "") or "", email, gb, amount_paid, safe_url)
    except Exception:
        logger.exception("Service created but purchase log notification failed")
