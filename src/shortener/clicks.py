"""Click counting that never slows down a redirect.

Redirects only bump an in-memory counter. A background task flushes the totals to the
database every few seconds with `clicks = clicks + n`, which is additive, so it stays
correct when several workers flush their own buffers.
"""

from __future__ import annotations

import asyncio
import logging
from collections import Counter

from sqlalchemy import update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from shortener.links.models import Link

logger = logging.getLogger(__name__)


class ClickBuffer:
    def __init__(self) -> None:
        self._pending: Counter[int] = Counter()

    def record(self, link_id: int) -> None:
        self._pending[link_id] += 1

    async def flush(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        if not self._pending:
            return
        batch, self._pending = self._pending, Counter()
        try:
            async with session_factory() as session, session.begin():
                for link_id, count in batch.items():
                    await session.execute(
                        update(Link).where(Link.id == link_id).values(clicks=Link.clicks + count)
                    )
        except Exception:
            # Keep the counts and try again on the next flush.
            self._pending.update(batch)
            logger.exception("click_flush_failed", extra={"links": len(batch)})

    async def run(
        self, session_factory: async_sessionmaker[AsyncSession], interval_seconds: float
    ) -> None:
        try:
            while True:
                await asyncio.sleep(interval_seconds)
                await self.flush(session_factory)
        finally:
            await asyncio.shield(self.flush(session_factory))  # final flush on shutdown
