"""Fixed-window rate limiter backed by the shared cache (Redis or memory)."""

from __future__ import annotations

import time
from dataclasses import dataclass

from shortener.cache import Cache


@dataclass(frozen=True, slots=True)
class RateLimitResult:
    allowed: bool
    retry_after_seconds: int


class RateLimiter:
    def __init__(self, cache: Cache, limit: int, window_seconds: int = 60) -> None:
        self._cache = cache
        self._limit = limit
        self._window = window_seconds

    async def hit(self, identity: str) -> RateLimitResult:
        now = int(time.time())
        window_id = now // self._window
        count = await self._cache.incr_window(f"rl:{identity}:{window_id}", self._window)
        retry_after = self._window - (now % self._window)
        return RateLimitResult(allowed=count <= self._limit, retry_after_seconds=retry_after)
