"""Bounded async queue + worker pool for downloads."""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Awaitable, Callable

from utils.logger import get_logger

logger = get_logger(__name__)


@dataclass
class QueueJob:
    coro_factory: Callable[[], Awaitable[None]]
    on_queued: Callable[[int], Awaitable[None]] | None = None
    future: asyncio.Future = field(default_factory=lambda: asyncio.get_event_loop().create_future())


class DownloadQueue:
    """Limits concurrent downloads via N workers reading from one queue."""

    def __init__(self, max_concurrent: int = 2, max_queue_size: int | None = None) -> None:
        self.max_concurrent = max(1, max_concurrent)
        # When pending jobs reach this number, the bot is considered overloaded
        # and new requests should be politely rejected by handlers.
        self.max_queue_size = max_queue_size if max_queue_size is not None else self.max_concurrent * 5
        self._queue: asyncio.Queue[QueueJob] = asyncio.Queue()
        self._workers: list[asyncio.Task] = []
        self._running = False

    @property
    def pending_count(self) -> int:
        return self._queue.qsize()

    @property
    def is_overloaded(self) -> bool:
        return self._queue.qsize() >= self.max_queue_size

    async def start(self) -> None:
        if self._running:
            return
        self._running = True
        for i in range(self.max_concurrent):
            self._workers.append(asyncio.create_task(self._worker(i + 1)))
        logger.info("DownloadQueue started with %d worker(s)", self.max_concurrent)

    async def stop(self) -> None:
        if not self._running:
            return
        self._running = False
        for task in self._workers:
            task.cancel()
        for task in self._workers:
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass
        self._workers.clear()
        logger.info("DownloadQueue stopped")

    async def submit(
        self,
        coro_factory: Callable[[], Awaitable[None]],
        on_queued: Callable[[int], Awaitable[None]] | None = None,
    ) -> asyncio.Future:
        job = QueueJob(coro_factory=coro_factory, on_queued=on_queued)
        await self._queue.put(job)
        position = self._queue.qsize()
        if on_queued is not None:
            try:
                await on_queued(position)
            except Exception as exc:
                logger.warning("on_queued failed: %s", exc)
        return job.future

    async def _worker(self, worker_id: int) -> None:
        logger.info("Worker %d ready", worker_id)
        while self._running:
            try:
                job = await self._queue.get()
            except asyncio.CancelledError:
                break
            try:
                await job.coro_factory()
                if not job.future.done():
                    job.future.set_result(None)
            except Exception as exc:
                logger.exception("Worker %d job failed: %s", worker_id, exc)
                if not job.future.done():
                    job.future.set_exception(exc)
            finally:
                self._queue.task_done()
