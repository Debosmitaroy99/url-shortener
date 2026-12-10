"""Cache abstraction: Redis when REDIS_URL is set, otherwise an in-process LRU cache.

The Redis implementation fails open: if Redis is unreachable, reads behave like cache
misses (the database answers instead) and rate limiting is skipped rather than blocking
every request.
"""

from __future__ import annotations

import logging
import time
from collections import OrderedDict
from typing import Protocol

from redis.asyncio import Redis
from redis.exceptions import RedisError

from shortener.config import Settings

logger = logging.getLogger(__name__)

# Stored for codes known not to exist, so repeated lookups of junk codes skip the database.
NEGATIVE = "__missing__"


class Cache(Protocol):
    backend: str

    async def get(self, key: str) -> str | None: ...
    async def set(self, key: str, value: str, ttl_seconds: int) -> None: ...
    async def delete(self, key: str) -> None: ...
    async def incr_window(self, key: str, window_seconds: int) -> int: ...
    async def ping(self) -> bool: ...
    async def close(self) -> None: ...


class MemoryCache:
    """Bounded LRU cache with per-key TTL. Per-process: use Redis when running >1 worker."""

    backend = "memory"

    def __init__(self, max_entries: int) -> None:
        self._data: OrderedDict[str, tuple[str, float]] = OrderedDict()
        self._max_entries = max_entries

    def _live_item(self, key: str) -> tuple[str, float] | None:
        item = self._data.get(key)
        if item is None:
            return None
        if item[1] <= time.monotonic():
            self._data.pop(key, None)
            return None
        self._data.move_to_end(key)
        return item

    def _store(self, key: str, value: str, expires_at: float) -> None:
        self._data[key] = (value, expires_at)
        self._data.move_to_end(key)
        while len(self._data) > self._max_entries:
            self._data.popitem(last=False)

    async def get(self, key: str) -> str | None:
        item = self._live_item(key)
        return item[0] if item else None

    async def set(self, key: str, value: str, ttl_seconds: int) -> None:
        self._store(key, value, time.monotonic() + ttl_seconds)

    async def delete(self, key: str) -> None:
        self._data.pop(key, None)

    async def incr_window(self, key: str, window_seconds: int) -> int:
        item = self._live_item(key)
        if item is None:
            self._store(key, "1", time.monotonic() + window_seconds)
            return 1
        count = int(item[0]) + 1
        self._store(key, str(count), item[1])
        return count

    async def ping(self) -> bool:
        return True

    async def close(self) -> None:
        self._data.clear()


class RedisCache:
    backend = "redis"

    def __init__(self, url: str) -> None:
        self._client: Redis = Redis.from_url(
            url,
            decode_responses=True,
            socket_timeout=0.5,
            socket_connect_timeout=0.5,
            health_check_interval=30,
        )

    @staticmethod
    def _degraded(operation: str, exc: RedisError) -> None:
        logger.warning("redis_unavailable", extra={"operation": operation, "error": str(exc)})

    async def get(self, key: str) -> str | None:
        try:
            value = await self._client.get(key)
        except RedisError as exc:
            self._degraded("get", exc)
            return None
        return str(value) if value is not None else None

    async def set(self, key: str, value: str, ttl_seconds: int) -> None:
        try:
            await self._client.set(key, value, ex=ttl_seconds)
        except RedisError as exc:
            self._degraded("set", exc)

    async def delete(self, key: str) -> None:
        try:
            await self._client.delete(key)
        except RedisError as exc:
            self._degraded("delete", exc)

    async def incr_window(self, key: str, window_seconds: int) -> int:
        try:
            async with self._client.pipeline(transaction=True) as pipe:
                pipe.incr(key)
                pipe.expire(key, window_seconds, nx=True)
                count, _ = await pipe.execute()
        except RedisError as exc:
            self._degraded("incr_window", exc)
            return 0  # fail open: never block traffic because Redis is down
        return int(count)

    async def ping(self) -> bool:
        try:
            return bool(await self._client.ping())
        except RedisError:
            return False

    async def close(self) -> None:
        await self._client.aclose()


def build_cache(settings: Settings) -> Cache:
    if settings.redis_url:
        return RedisCache(settings.redis_url)
    return MemoryCache(settings.memory_cache_max_entries)
