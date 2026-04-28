"""Aggregate handlers into one router so main.py stays clean."""
from __future__ import annotations

from aiogram import Dispatcher

from .start import router as start_router
from .download import router as download_router


def register_all_handlers(dp: Dispatcher) -> None:
    dp.include_router(start_router)
    dp.include_router(download_router)
