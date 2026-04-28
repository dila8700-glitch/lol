"""/start, /help, /swag command handlers."""
from __future__ import annotations

from aiogram import Router
from aiogram.filters import CommandStart, Command
from aiogram.types import Message

from services.queue_manager import DownloadQueue
from services.stats import UsageStats

router = Router(name="start")

WELCOME = (
    "👋 <b>Привет!</b>\n\n"
    "Отправь мне ссылку на YouTube видео или Shorts, "
    "и я скачаю его в лучшем качестве.\n\n"
    "Поддерживаются:\n"
    "• youtube.com/watch?v=…\n"
    "• youtu.be/…\n"
    "• youtube.com/shorts/…\n\n"
    "После отправки ссылки выбери качество — 1080p, 720p, 480p или только аудио (MP3 320 kbps)."
)

HELP = (
    "ℹ️ <b>Как пользоваться</b>\n\n"
    "1. Отправь ссылку на видео.\n"
    "2. Выбери качество кнопкой.\n"
    "3. Дождись окончания загрузки — я пришлю файл.\n\n"
    "Если файл больше 50 МБ, он придёт документом, а не видео.\n"
    "Команды:\n"
    "/start — начать заново\n"
    "/help — эта справка\n"
    "/swag — статистика пользователей"
)

OVERLOADED = (
    "🥵 <b>Бот сейчас перегружен.</b>\n\n"
    "Слишком много загрузок в очереди ({pending}/{limit}). "
    "Подожди минутку и пришли ссылку снова — я разгребу и возьмусь за твою."
)


def overloaded_text(queue: DownloadQueue) -> str:
    return OVERLOADED.format(pending=queue.pending_count, limit=queue.max_queue_size)


@router.message(CommandStart())
async def cmd_start(message: Message, queue: DownloadQueue, stats: UsageStats) -> None:
    if message.from_user:
        await stats.record(message.from_user.id)
    if queue.is_overloaded:
        await message.answer(overloaded_text(queue))
        return
    await message.answer(WELCOME)


@router.message(Command("help"))
async def cmd_help(message: Message, stats: UsageStats) -> None:
    if message.from_user:
        await stats.record(message.from_user.id)
    await message.answer(HELP)


@router.message(Command("swag"))
async def cmd_swag(message: Message, stats: UsageStats, queue: DownloadQueue) -> None:
    if message.from_user:
        await stats.record(message.from_user.id)
    counts = await stats.counts()
    text = (
        "📊 <b>Статистика бота</b>\n\n"
        f"👤 За сутки: <b>{counts.day}</b>\n"
        f"📅 За месяц: <b>{counts.month}</b>\n"
        f"🌍 За всё время: <b>{counts.all_time}</b>\n\n"
        f"💬 Всего обращений: {counts.total_events}\n"
        f"⚙️ Очередь сейчас: {queue.pending_count}/{queue.max_queue_size}"
    )
    await message.answer(text)
