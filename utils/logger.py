"""Logging setup — console + rotating file."""
from __future__ import annotations

import logging
import os
from logging.handlers import RotatingFileHandler
from pathlib import Path

LOG_DIR = Path(os.getenv("LOG_DIR", "logs"))
LOG_DIR.mkdir(parents=True, exist_ok=True)
LOG_FILE = LOG_DIR / "bot.log"

_FORMAT = "%(asctime)s | %(levelname)-8s | %(name)s | %(message)s"
_LEVEL = os.getenv("LOG_LEVEL", "INFO").upper()

_initialized = False


def _setup_root() -> None:
    global _initialized
    if _initialized:
        return
    root = logging.getLogger()
    root.setLevel(_LEVEL)

    fmt = logging.Formatter(_FORMAT)

    console = logging.StreamHandler()
    console.setLevel(_LEVEL)
    console.setFormatter(fmt)
    root.addHandler(console)

    file_handler = RotatingFileHandler(
        LOG_FILE, maxBytes=5_000_000, backupCount=5, encoding="utf-8"
    )
    file_handler.setLevel(_LEVEL)
    file_handler.setFormatter(fmt)
    root.addHandler(file_handler)

    # Quiet noisy libs
    logging.getLogger("aiogram.event").setLevel(logging.WARNING)
    logging.getLogger("aiohttp.access").setLevel(logging.WARNING)

    _initialized = True


def get_logger(name: str) -> logging.Logger:
    _setup_root()
    return logging.getLogger(name)
