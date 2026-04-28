"""yt-dlp integration with 2026-friendly bypass options."""
from __future__ import annotations

import asyncio
import os
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

import yt_dlp

from utils.cleanup import DOWNLOADS_DIR
from utils.logger import get_logger

logger = get_logger(__name__)

# Order matters — the first client that works for the video wins.
_PLAYER_CLIENT_FALLBACKS: list[list[str]] = [
    ["web", "android", "ios", "web_embedded"],
    ["android", "ios"],
    ["ios"],
    ["tv_embedded"],
    ["mweb"],
]

_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/131.0.0.0 Safari/537.36"
)


class DownloadError(Exception):
    """Friendly error raised when download fails."""

    def __init__(self, message_ru: str, *, original: BaseException | None = None) -> None:
        super().__init__(message_ru)
        self.message_ru = message_ru
        self.original = original


@dataclass
class DownloadResult:
    file_path: Path
    info: dict
    is_audio: bool


# Quality choice → yt-dlp format string + audio flag.
def _format_for_quality(quality: str) -> tuple[str, bool]:
    quality = quality.lower()
    if quality in ("audio", "wav"):
        return ("bestaudio/best", True)
    if quality == "1080":
        return (
            "bestvideo[height<=1080][ext=mp4]+bestaudio[ext=m4a]/"
            "bestvideo[height<=1080]+bestaudio/"
            "best[height<=1080]/best",
            False,
        )
    if quality == "720":
        return (
            "bestvideo[height<=720][ext=mp4]+bestaudio[ext=m4a]/"
            "bestvideo[height<=720]+bestaudio/"
            "best[height<=720]/best",
            False,
        )
    if quality == "480":
        return (
            "bestvideo[height<=480][ext=mp4]+bestaudio[ext=m4a]/"
            "bestvideo[height<=480]+bestaudio/"
            "best[height<=480]/best",
            False,
        )
    # Default to best up to 1080p.
    return (
        "bestvideo[height<=1080][ext=mp4]+bestaudio[ext=m4a]/"
        "bestvideo[height<=1080]+bestaudio/"
        "best[height<=1080]/best",
        False,
    )


def _build_ydl_opts(
    *,
    quality: str,
    work_dir: Path,
    progress_hook: Callable[[dict], None],
    player_clients: list[str],
) -> dict[str, Any]:
    fmt, is_audio = _format_for_quality(quality)
    opts: dict[str, Any] = {
        "format": fmt,
        "outtmpl": str(work_dir / "%(id)s.%(ext)s"),
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "restrictfilenames": True,
        "geo_bypass": True,
        "retries": 10,
        "fragment_retries": 10,
        "concurrent_fragment_downloads": 4,
        "sleep_interval": 1,
        "max_sleep_interval": 5,
        "socket_timeout": 30,
        "extractor_args": {"youtube": {"player_client": player_clients}},
        "http_headers": {
            "User-Agent": _USER_AGENT,
            "Accept-Language": "en-US,en;q=0.9,ru;q=0.8",
        },
        "progress_hooks": [progress_hook],
        "merge_output_format": "mp4",
        "overwrites": True,
        "nocheckcertificate": True,
    }

    # curl-cffi impersonation — only set if curl-cffi is installed AND yt-dlp
    # exposes the ImpersonateTarget API (it expects an object, not a string).
    try:
        import curl_cffi  # noqa: F401
        from yt_dlp.networking.impersonate import ImpersonateTarget

        opts["impersonate"] = ImpersonateTarget("chrome")
    except Exception:
        pass

    if is_audio:
        if quality.lower() == "wav":
            opts["postprocessors"] = [
                {
                    "key": "FFmpegExtractAudio",
                    "preferredcodec": "wav",
                    "preferredquality": "0",
                }
            ]
        else:
            opts["postprocessors"] = [
                {
                    "key": "FFmpegExtractAudio",
                    "preferredcodec": "mp3",
                    "preferredquality": "320",
                }
            ]

    return opts


def _classify_error(exc: BaseException) -> str:
    msg = str(exc).lower()
    if "private" in msg:
        return "Видео приватное и недоступно для скачивания."
    if "members-only" in msg or "members only" in msg or "join this channel" in msg:
        return "Это видео доступно только подписчикам канала."
    if "age" in msg and "restrict" in msg:
        return "Видео имеет возрастное ограничение и недоступно без авторизации."
    if "geo" in msg or "not available in your country" in msg or "country" in msg:
        return "Видео недоступно в этом регионе."
    if "live event" in msg or "is live" in msg:
        return "Прямые трансляции пока не поддерживаются."
    if "video unavailable" in msg or "removed" in msg or "no longer available" in msg:
        return "Видео недоступно или удалено."
    if "sign in to confirm" in msg or "not a bot" in msg or "captcha" in msg:
        return "YouTube требует подтверждение, что вы не бот. Попробуйте позже."
    if "http error 403" in msg or "forbidden" in msg:
        return "YouTube отклонил запрос (403). Попробуйте позже."
    if "http error 429" in msg or "too many requests" in msg:
        return "Слишком много запросов к YouTube. Попробуйте через пару минут."
    if "unsupported url" in msg:
        return "Эта ссылка не поддерживается."
    return "Не удалось скачать видео. Попробуйте позже."


def _run_download(opts: dict[str, Any], url: str) -> dict:
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=True)
        # yt-dlp returns the actual on-disk path here after post-processing.
        return ydl.sanitize_info(info)


def _resolved_path(info: dict, work_dir: Path, is_audio: bool) -> Path:
    # Try the post-processed path first.
    requested = info.get("requested_downloads") or []
    for entry in requested:
        path = entry.get("filepath")
        if path and Path(path).exists():
            return Path(path)
    # Fallback to the merged output path.
    path = info.get("filepath") or info.get("_filename")
    if path and Path(path).exists():
        return Path(path)
    # Last resort: pick any file in the work dir.
    candidates = sorted(work_dir.glob("*"), key=lambda p: p.stat().st_mtime, reverse=True)
    if candidates:
        if is_audio:
            for c in candidates:
                if c.suffix.lower() in {".mp3", ".wav", ".m4a", ".opus", ".webm", ".flac"}:
                    return c
        return candidates[0]
    raise DownloadError("Файл скачан, но не найден на диске.")


async def download_video(
    url: str,
    quality: str,
    progress_hook: Callable[[dict], None],
) -> DownloadResult:
    """Download a YouTube video, returning the file path and metadata.

    Tries multiple `player_client` fallbacks until one works.
    """

    work_dir = DOWNLOADS_DIR / uuid.uuid4().hex
    work_dir.mkdir(parents=True, exist_ok=True)

    last_exc: BaseException | None = None
    is_audio = _format_for_quality(quality)[1]

    for clients in _PLAYER_CLIENT_FALLBACKS:
        opts = _build_ydl_opts(
            quality=quality,
            work_dir=work_dir,
            progress_hook=progress_hook,
            player_clients=clients,
        )
        try:
            logger.info("Download attempt url=%s clients=%s", url, clients)
            info = await asyncio.to_thread(_run_download, opts, url)
            file_path = _resolved_path(info, work_dir, is_audio)
            logger.info("Download ok url=%s file=%s", url, file_path)
            return DownloadResult(file_path=file_path, info=info, is_audio=is_audio)
        except yt_dlp.utils.DownloadError as exc:
            last_exc = exc
            logger.warning("Attempt failed clients=%s err=%s", clients, exc)
            continue
        except Exception as exc:
            last_exc = exc
            logger.exception("Unexpected error clients=%s", clients)
            continue

    # All client variants failed — clean up and raise a friendly error.
    from utils.cleanup import remove_path

    remove_path(work_dir)
    raise DownloadError(_classify_error(last_exc) if last_exc else "Не удалось скачать видео.", original=last_exc)


def file_size(path: Path) -> int:
    try:
        return path.stat().st_size
    except OSError:
        return 0
