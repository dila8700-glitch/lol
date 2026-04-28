"""Temp folder helpers."""
from __future__ import annotations

import os
import shutil
from pathlib import Path

from utils.logger import get_logger

logger = get_logger(__name__)

DOWNLOADS_DIR = Path(os.getenv("DOWNLOADS_DIR", "downloads"))
DOWNLOADS_DIR.mkdir(parents=True, exist_ok=True)


def cleanup_downloads() -> None:
    """Remove everything under the downloads dir."""
    if not DOWNLOADS_DIR.exists():
        return
    for entry in DOWNLOADS_DIR.iterdir():
        try:
            if entry.is_dir():
                shutil.rmtree(entry, ignore_errors=True)
            else:
                entry.unlink(missing_ok=True)
        except Exception as exc:
            logger.warning("Failed to remove %s: %s", entry, exc)


def remove_path(path: str | os.PathLike) -> None:
    p = Path(path)
    try:
        if p.is_dir():
            shutil.rmtree(p, ignore_errors=True)
        else:
            p.unlink(missing_ok=True)
    except Exception as exc:
        logger.warning("Failed to remove %s: %s", path, exc)
