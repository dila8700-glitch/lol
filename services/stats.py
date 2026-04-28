"""Lightweight SQLite-backed usage stats: unique users per day / month / all time."""
from __future__ import annotations

import asyncio
import os
import sqlite3
import time
from pathlib import Path
from typing import NamedTuple

from utils.logger import get_logger

logger = get_logger(__name__)


class UsageCounts(NamedTuple):
    day: int
    month: int
    all_time: int
    total_events: int


class UsageStats:
    """Records each user interaction and exposes unique-user counts.

    Storage: a tiny SQLite file with one row per (user_id, event_ts).
    Counts are computed as DISTINCT user_id over rolling windows.
    """

    DAY_SECS = 24 * 60 * 60
    MONTH_SECS = 30 * 24 * 60 * 60

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = asyncio.Lock()
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=10)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS events (
                    user_id INTEGER NOT NULL,
                    ts      INTEGER NOT NULL
                )
                """
            )
            conn.execute("CREATE INDEX IF NOT EXISTS idx_events_ts ON events(ts)")
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_events_user_ts ON events(user_id, ts)"
            )
            conn.commit()

    async def record(self, user_id: int) -> None:
        if not user_id:
            return
        ts = int(time.time())
        async with self._lock:
            try:
                await asyncio.to_thread(self._record_sync, user_id, ts)
            except Exception as exc:
                logger.warning("stats record failed: %s", exc)

    def _record_sync(self, user_id: int, ts: int) -> None:
        with self._connect() as conn:
            conn.execute("INSERT INTO events(user_id, ts) VALUES (?, ?)", (user_id, ts))
            conn.commit()

    async def counts(self) -> UsageCounts:
        try:
            return await asyncio.to_thread(self._counts_sync)
        except Exception as exc:
            logger.warning("stats counts failed: %s", exc)
            return UsageCounts(0, 0, 0, 0)

    def _counts_sync(self) -> UsageCounts:
        now = int(time.time())
        day_cut = now - self.DAY_SECS
        month_cut = now - self.MONTH_SECS
        with self._connect() as conn:
            cur = conn.cursor()
            cur.execute(
                "SELECT COUNT(DISTINCT user_id) FROM events WHERE ts >= ?",
                (day_cut,),
            )
            day = int(cur.fetchone()[0] or 0)
            cur.execute(
                "SELECT COUNT(DISTINCT user_id) FROM events WHERE ts >= ?",
                (month_cut,),
            )
            month = int(cur.fetchone()[0] or 0)
            cur.execute("SELECT COUNT(DISTINCT user_id) FROM events")
            all_time = int(cur.fetchone()[0] or 0)
            cur.execute("SELECT COUNT(*) FROM events")
            total_events = int(cur.fetchone()[0] or 0)
            return UsageCounts(day, month, all_time, total_events)


def default_stats_path() -> str:
    return os.getenv("STATS_DB", str(Path(__file__).resolve().parent.parent / "data" / "stats.db"))
