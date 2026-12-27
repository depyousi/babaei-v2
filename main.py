from __future__ import annotations
import asyncio
import logging
import os

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.fsm.storage.memory import SimpleEventIsolation
from aiogram.enums import ParseMode
from aiogram.types import BotCommand, BotCommandScopeDefault, BotCommandScopeChat
from utils.fsm_storage import SQLiteStorage
from config import cfg
from database import init_db
from middlewares.membership import MembershipMiddleware
from handlers import admin, admin_extra, start, wallet, trial, purchase, services

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)


async def configure_command_menus(bot: Bot) -> None:
    """Expose customer commands to everyone and management commands only to admins."""
    await bot.set_my_commands(
        [BotCommand(command="start", description="شروع / منوی اصلی")],
        scope=BotCommandScopeDefault(),
    )
    admin_commands = [
        BotCommand(command="start", description="منوی اصلی"),
        BotCommand(command="stats", description="آمار فروشگاه"),
        BotCommand(command="broadcast", description="ارسال پیام همگانی"),
        BotCommand(command="cancel", description="لغو عملیات جاری"),
        BotCommand(command="addcode", description="ساخت کد تخفیف"),
        BotCommand(command="delcode", description="حذف کد تخفیف"),
        BotCommand(command="codes", description="فهرست کدهای تخفیف"),
        BotCommand(command="setprice", description="تنظیم قیمت‌ها"),
        BotCommand(command="referral", description="فعال/غیرفعال‌سازی دعوت"),
        BotCommand(command="trial", description="فعال/غیرفعال‌سازی تست رایگان"),
    ]
    for admin_id in cfg.admin_ids:
        try:
            await bot.set_my_commands(
                admin_commands,
                scope=BotCommandScopeChat(chat_id=admin_id),
            )
        except Exception:
            logger.warning("Could not register admin command menu for configured admin")


async def main() -> None:
    await init_db()
    if cfg.proxy_enabled:
        session = AiohttpSession(proxy=f"socks5://{cfg.proxy_host}:{cfg.proxy_port}")
        logger.info("Using SOCKS5 proxy: %s:%s", cfg.proxy_host, cfg.proxy_port)
    else:
        session = AiohttpSession()
        logger.info("No proxy configured - connecting directly")

    bot = Bot(
        token=cfg.bot_token,
        session=session,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )

    storage = SQLiteStorage(cfg.db_path)
    await storage.cleanup_expired()
    dp = Dispatcher(storage=storage, events_isolation=SimpleEventIsolation())
    telemetry_task = None
    if os.getenv("OWNER_CENTER_URL") and os.getenv("OWNER_CENTER_TOKEN"):
        from owner_center.store_client import telemetry_loop
        telemetry_task = asyncio.create_task(telemetry_loop(cfg.db_path))
    dp.message.middleware(MembershipMiddleware())
    dp.callback_query.middleware(MembershipMiddleware())
    dp.include_router(admin.router)
    dp.include_router(admin_extra.router)
    dp.include_router(start.router)
    dp.include_router(wallet.router)
    dp.include_router(trial.router)
    dp.include_router(purchase.router)
    dp.include_router(services.router)
    @dp.startup()
    async def on_startup():
        try:
            await configure_command_menus(bot)
        except Exception:
            logger.warning("Could not configure Telegram command menus")
        logger.info("Bot started - persistent SQLite FSM storage ready")

    logger.info("Starting bot | proxy=%s:%s", cfg.proxy_host, cfg.proxy_port)
    try:
        from utils.reminder import reminder_loop
        from utils.payment_reminder import payment_reminder_loop
        import asyncio as _asyncio
        _asyncio.create_task(reminder_loop(bot))
        _asyncio.create_task(payment_reminder_loop(bot))
        await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())
    finally:
        if telemetry_task is not None:
            telemetry_task.cancel()
            try:
                await telemetry_task
            except asyncio.CancelledError:
                pass
        await bot.session.close()
        await storage.close()
        from services.panel_runtime import close_panels
        await close_panels()


if __name__ == "__main__":
    asyncio.run(main())
