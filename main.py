"""Telegram YouTube & Shorts Downloader Bot — entry point."""
from __future__ import annotations

import asyncio
import os
import sys

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode

from handlers import register_all_handlers
from services.queue_manager import DownloadQueue
from services.stats import UsageStats, default_stats_path
from utils.cleanup import cleanup_downloads
from utils.logger import get_logger

logger = get_logger(__name__)


async def on_startup(bot: Bot) -> None:
    me = await bot.get_me()
    logger.info("Bot started: @%s (id=%s)", me.username, me.id)


async def on_shutdown(bot: Bot, queue: DownloadQueue) -> None:
    logger.info("Shutting down ...")
    await queue.stop()
    await bot.session.close()
    cleanup_downloads()
    logger.info("Shutdown complete")


async def main() -> None:
    token = os.getenv("BOT_TOKEN")
    if not token:
        logger.error("BOT_TOKEN environment variable is not set")
        sys.exit(1)

    bot = Bot(
        token=token,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )
    dp = Dispatcher()

    queue = DownloadQueue(
        max_concurrent=int(os.getenv("MAX_CONCURRENT", "2")),
        max_queue_size=int(os.getenv("MAX_QUEUE_SIZE", "10")),
    )
    await queue.start()

    stats = UsageStats(default_stats_path())

    dp["queue"] = queue
    dp["stats"] = stats

    register_all_handlers(dp)

    dp.startup.register(on_startup)

    try:
        await bot.delete_webhook(drop_pending_updates=True)
        await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())
    finally:
        await on_shutdown(bot, queue)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit):
        logger.info("Bot stopped by user")
