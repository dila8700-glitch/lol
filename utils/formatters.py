"""Helpers for formatting durations, sizes, speeds, captions."""
from __future__ import annotations

from html import escape


def format_size(num_bytes: float | int | None) -> str:
    if not num_bytes or num_bytes < 0:
        return "—"
    units = ("Б", "КБ", "МБ", "ГБ", "ТБ")
    size = float(num_bytes)
    for unit in units:
        if size < 1024 or unit == units[-1]:
            return f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} {units[-1]}"


def format_speed(bytes_per_sec: float | int | None) -> str:
    if not bytes_per_sec or bytes_per_sec <= 0:
        return "—"
    return f"{format_size(bytes_per_sec)}/с"


def format_eta(seconds: float | int | None) -> str:
    if seconds is None or seconds < 0:
        return "—"
    seconds = int(seconds)
    if seconds < 60:
        return f"{seconds} сек"
    if seconds < 3600:
        m, s = divmod(seconds, 60)
        return f"{m} мин {s} сек"
    h, rem = divmod(seconds, 3600)
    m, _ = divmod(rem, 60)
    return f"{h} ч {m} мин"


def format_duration(seconds: float | int | None) -> str:
    if not seconds or seconds <= 0:
        return "—"
    seconds = int(seconds)
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h}:{m:02d}:{s:02d}"
    return f"{m}:{s:02d}"


def progress_bar(percent: float, width: int = 12) -> str:
    percent = max(0.0, min(100.0, percent))
    filled = int(round(percent / 100 * width))
    return "█" * filled + "░" * (width - filled)


def make_caption(info: dict) -> str:
    title = escape(str(info.get("title") or "Без названия"))
    uploader = escape(str(info.get("uploader") or info.get("channel") or "—"))
    duration = format_duration(info.get("duration"))
    return (
        f"<b>{title}</b>\n"
        f"👤 {uploader}\n"
        f"⏱ {duration}\n\n"
        f"Скачано с помощью: @youtube_shit_bot\n"
        f"здесь был вастрол"
    )
