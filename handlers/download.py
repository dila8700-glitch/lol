"""Link detection, quality picker, queue submission, progress, sending."""
from __future__ import annotations

import asyncio
import secrets
import time
from dataclasses import dataclass

from aiogram import Bot, F, Router
from aiogram.exceptions import TelegramBadRequest, TelegramRetryAfter
from aiogram.types import (
    CallbackQuery,
    FSInputFile,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

from services.downloader import DownloadError, download_video, file_size
from services.queue_manager import DownloadQueue
from services.stats import UsageStats
from utils.cleanup import remove_path
from utils.formatters import (
    format_eta,
    format_size,
    format_speed,
    make_caption,
    progress_bar,
)
from utils.logger import get_logger
from utils.youtube import find_youtube_url

logger = get_logger(__name__)
router = Router(name="download")

# Telegram bot upload limit for regular bots is 50 MB.
TELEGRAM_BOT_FILE_LIMIT = 50 * 1024 * 1024
# Documents from a bot can be up to 2 GB; we still warn on huge files.
HARD_UPLOAD_LIMIT = 2 * 1024 * 1024 * 1024

# In-memory map of pending requests so a callback knows which URL to use.
# Keyed by chat_id:message_id of the picker message.
_PENDING: dict[str, "PendingRequest"] = {}

# Per-user simple anti-flood: timestamp of last request.
_LAST_REQUEST_AT: dict[int, float] = {}
_FLOOD_INTERVAL_SECS = 1.5


@dataclass
class PendingRequest:
    url: str
    user_id: int


def _quality_keyboard(key: str) -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton(text="🎬 Лучшее (до 1080p)", callback_data=f"q:{key}:1080")],
        [
            InlineKeyboardButton(text="📺 720p", callback_data=f"q:{key}:720"),
            InlineKeyboardButton(text="📱 480p", callback_data=f"q:{key}:480"),
        ],
        [InlineKeyboardButton(text="🎵 Только аудио (MP3 320)", callback_data=f"q:{key}:audio")],
        [InlineKeyboardButton(text="🎚 wav для рэперов", callback_data=f"q:{key}:wav")],
        [InlineKeyboardButton(text="❌ Отмена", callback_data=f"q:{key}:cancel")],
    ]
    return InlineKeyboardMarkup(inline_keyboard=rows)


def _new_key() -> str:
    # Short token without colons so callback_data parsing is unambiguous.
    return secrets.token_urlsafe(8)


_FORBIDDEN_FN_CHARS = '<>:"/\\|?*\x00'


def _safe_filename(title: str | None, ext: str) -> str:
    """Build a friendly filename for Telegram from the video title."""
    base = (title or "video").strip()
    for ch in _FORBIDDEN_FN_CHARS:
        base = base.replace(ch, " ")
    # Collapse whitespace and trim trailing dots/spaces (Windows-unfriendly).
    base = " ".join(base.split()).strip(" .")
    if not base:
        base = "video"
    if len(base) > 120:
        base = base[:120].rstrip()
    if not ext.startswith("."):
        ext = "." + ext
    return base + ext


@router.message(F.text)
async def on_link(message: Message, queue: DownloadQueue, stats: UsageStats) -> None:
    user_id = message.from_user.id if message.from_user else 0

    # Tiny anti-flood guard.
    now = time.monotonic()
    last = _LAST_REQUEST_AT.get(user_id, 0.0)
    if now - last < _FLOOD_INTERVAL_SECS:
        return
    _LAST_REQUEST_AT[user_id] = now

    url = find_youtube_url(message.text)
    if not url:
        await message.answer(
            "🤔 Не вижу ссылки на YouTube. Отправь корректный URL "
            "(youtube.com, youtu.be или Shorts)."
        )
        return

    # Count this user before any other branching.
    await stats.record(user_id)

    if queue.is_overloaded:
        await message.answer(
            "🥵 <b>Бот сейчас перегружен.</b>\n\n"
            f"Слишком много загрузок в очереди ({queue.pending_count}/{queue.max_queue_size}). "
            "Подожди минутку и пришли ссылку снова — я разгребу и возьмусь за твою."
        )
        return

    key = _new_key()
    _PENDING[key] = PendingRequest(url=url, user_id=user_id)
    await message.answer(
        "🔗 Ссылка получена.\nВыбери качество:",
        reply_markup=_quality_keyboard(key),
    )


@router.callback_query(F.data.startswith("q:"))
async def on_quality(call: CallbackQuery, bot: Bot, queue: DownloadQueue) -> None:
    if not call.data or not call.message:
        await call.answer()
        return

    try:
        _, key, choice = call.data.split(":", 2)
    except ValueError:
        await call.answer()
        return

    pending = _PENDING.get(key)
    if not pending:
        await call.answer("Запрос устарел. Отправь ссылку ещё раз.", show_alert=True)
        try:
            await call.message.edit_reply_markup(reply_markup=None)
        except TelegramBadRequest:
            pass
        return

    if call.from_user.id != pending.user_id:
        await call.answer("Эта кнопка не для тебя.", show_alert=True)
        return

    if choice == "cancel":
        _PENDING.pop(key, None)
        try:
            await call.message.edit_text("❌ Отменено.")
        except TelegramBadRequest:
            pass
        await call.answer()
        return

    _PENDING.pop(key, None)
    await call.answer("В очередь поставлено")

    status_msg = call.message
    try:
        await status_msg.edit_text("⌛ Ставлю в очередь…", reply_markup=None)
    except TelegramBadRequest:
        pass

    progress = ProgressUpdater(bot, status_msg.chat.id, status_msg.message_id)

    async def on_queued(position: int) -> None:
        if position <= 1:
            text = "▶️ Начинаю загрузку…"
        else:
            text = f"⌛ В очереди. Позиция: {position}"
        await progress.set_text(text)

    async def job() -> None:
        await _process_download(bot, pending.url, choice, status_msg, progress)

    await queue.submit(job, on_queued=on_queued)


class ProgressUpdater:
    """Edits a Telegram message with throttled progress updates."""

    def __init__(self, bot: Bot, chat_id: int, message_id: int) -> None:
        self.bot = bot
        self.chat_id = chat_id
        self.message_id = message_id
        self._last_text: str | None = None
        self._last_edit: float = 0.0
        self._last_percent: float = -100.0
        self._lock = asyncio.Lock()

    async def set_text(self, text: str, *, force: bool = False) -> None:
        async with self._lock:
            if not force and text == self._last_text:
                return
            self._last_text = text
            try:
                await self.bot.edit_message_text(
                    text, chat_id=self.chat_id, message_id=self.message_id
                )
                self._last_edit = time.monotonic()
            except TelegramRetryAfter as exc:
                await asyncio.sleep(exc.retry_after)
            except TelegramBadRequest:
                # message not modified, deleted, etc — ignore
                pass
            except Exception as exc:
                logger.debug("edit_message_text failed: %s", exc)

    async def progress(self, percent: float, downloaded: int, total: int | None,
                       speed: float | None, eta: float | None) -> None:
        # Throttle: only update on >=10% jump or every ~6s, whichever happens first.
        now = time.monotonic()
        if (
            percent - self._last_percent < 10
            and now - self._last_edit < 6
            and percent < 99.9
        ):
            return
        self._last_percent = percent

        bar = progress_bar(percent)
        text = (
            f"⬇️ Загрузка… {percent:.1f}%\n"
            f"<code>{bar}</code>\n"
            f"📦 {format_size(downloaded)}"
            f"{' / ' + format_size(total) if total else ''}\n"
            f"⚡ {format_speed(speed)} • ⏱ {format_eta(eta)}"
        )
        await self.set_text(text)

    async def post_processing(self) -> None:
        await self.set_text("🛠 Обрабатываю файл…", force=True)

    async def uploading(self) -> None:
        await self.set_text("📤 Отправляю в Telegram…", force=True)


def _hook_factory(progress: ProgressUpdater, loop: asyncio.AbstractEventLoop):
    """Create a yt-dlp progress hook that bridges to async ProgressUpdater."""

    def hook(d: dict) -> None:
        status = d.get("status")
        try:
            if status == "downloading":
                downloaded = int(d.get("downloaded_bytes") or 0)
                total = d.get("total_bytes") or d.get("total_bytes_estimate")
                total_int = int(total) if total else None
                if total_int:
                    percent = downloaded / total_int * 100
                else:
                    percent = float(
                        (d.get("_percent_str") or "0%").strip().rstrip("%")
                        or 0
                    )
                speed = d.get("speed")
                eta = d.get("eta")
                asyncio.run_coroutine_threadsafe(
                    progress.progress(percent, downloaded, total_int, speed, eta),
                    loop,
                )
            elif status == "finished":
                asyncio.run_coroutine_threadsafe(progress.post_processing(), loop)
        except Exception as exc:
            logger.debug("progress hook error: %s", exc)

    return hook


async def _process_download(
    bot: Bot,
    url: str,
    quality: str,
    status_msg: Message,
    progress: ProgressUpdater,
) -> None:
    file_path = None
    work_dir = None
    loop = asyncio.get_running_loop()
    hook = _hook_factory(progress, loop)

    try:
        result = await download_video(url, quality, hook)
        file_path = result.file_path
        work_dir = file_path.parent
        size = file_size(file_path)

        if size <= 0:
            raise DownloadError("Файл пустой — что-то пошло не так.")
        if size > HARD_UPLOAD_LIMIT:
            raise DownloadError(
                "Файл слишком большой для отправки в Telegram (>2 ГБ). "
                "Попробуй меньшее качество."
            )

        await progress.uploading()

        caption = make_caption(result.info)
        chat_id = status_msg.chat.id
        is_wav = file_path.suffix.lower() == ".wav"

        if result.is_audio:
            if size <= TELEGRAM_BOT_FILE_LIMIT and not is_wav:
                await bot.send_audio(
                    chat_id,
                    FSInputFile(str(file_path)),
                    caption=caption,
                    title=result.info.get("title"),
                    performer=result.info.get("uploader") or result.info.get("channel"),
                    duration=int(result.info.get("duration") or 0) or None,
                )
            else:
                # WAV (or any audio >50 MB) goes as document so it stays lossless
                # and bypasses Telegram's audio player size limits.
                doc_caption = caption
                if size > TELEGRAM_BOT_FILE_LIMIT:
                    doc_caption += f"\n\n📦 {format_size(size)} (отправлено файлом, > 50 МБ)"
                pretty_name = _safe_filename(
                    result.info.get("title"), file_path.suffix
                )
                await bot.send_document(
                    chat_id,
                    FSInputFile(str(file_path), filename=pretty_name),
                    caption=doc_caption,
                )
        elif size <= TELEGRAM_BOT_FILE_LIMIT:
            await bot.send_video(
                chat_id,
                FSInputFile(str(file_path)),
                caption=caption,
                supports_streaming=True,
                duration=int(result.info.get("duration") or 0) or None,
                width=int(result.info.get("width") or 0) or None,
                height=int(result.info.get("height") or 0) or None,
            )
        else:
            pretty_name = _safe_filename(result.info.get("title"), file_path.suffix)
            await bot.send_document(
                chat_id,
                FSInputFile(str(file_path), filename=pretty_name),
                caption=caption + f"\n\n📦 {format_size(size)} (отправлено как файл, видео > 50 МБ)",
            )

        try:
            await status_msg.edit_text("✅ Готово!")
        except TelegramBadRequest:
            pass

    except DownloadError as exc:
        logger.warning("Download failed: %s", exc.message_ru)
        await progress.set_text(f"❌ {exc.message_ru}", force=True)
    except TelegramRetryAfter as exc:
        await asyncio.sleep(exc.retry_after)
        await progress.set_text("❌ Telegram временно ограничивает отправку. Попробуй позже.", force=True)
    except Exception as exc:
        logger.exception("Unexpected error during download/send")
        await progress.set_text(f"❌ Произошла ошибка: {type(exc).__name__}.", force=True)
    finally:
        if work_dir is not None:
            remove_path(work_dir)
