"""Business logic for creating, resolving and managing links."""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from urllib.parse import urlsplit

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from shortener.cache import NEGATIVE, Cache
from shortener.clicks import ClickBuffer
from shortener.codes import is_well_formed
from shortener.config import Settings
from shortener.exceptions import (
    CodeGenerationError,
    InvalidTargetError,
    LinkExpiredError,
    LinkNotFoundError,
)
from shortener.links.models import Link, as_utc, utcnow
from shortener.links.repository import LinkRepository
from shortener.links.schemas import LinkCreate

logger = logging.getLogger(__name__)

CodeGenerator = Callable[[], str]


def cache_key(code: str) -> str:
    return f"link:{code}"


@dataclass(frozen=True, slots=True)
class ResolvedLink:
    link_id: int
    url: str
    expires_at: float | None  # unix timestamp

    def is_expired(self) -> bool:
        return self.expires_at is not None and self.expires_at <= time.time()

    def to_json(self) -> str:
        return json.dumps({"i": self.link_id, "u": self.url, "e": self.expires_at})

    @classmethod
    def from_json(cls, raw: str) -> ResolvedLink:
        data = json.loads(raw)
        return cls(link_id=int(data["i"]), url=str(data["u"]), expires_at=data["e"])

    @classmethod
    def from_link(cls, link: Link) -> ResolvedLink:
        expires = as_utc(link.expires_at).timestamp() if link.expires_at else None
        return cls(link_id=link.id, url=link.long_url, expires_at=expires)


class LinkService:
    def __init__(
        self,
        session: AsyncSession,
        cache: Cache,
        generate_code: CodeGenerator,
        clicks: ClickBuffer,
        settings: Settings,
    ) -> None:
        self._session = session
        self._repo = LinkRepository(session)
        self._cache = cache
        self._generate_code = generate_code
        self._clicks = clicks
        self._settings = settings

    async def create(self, payload: LinkCreate) -> Link:
        target = str(payload.url)
        self._reject_self_reference(target)
        expires_at = (
            utcnow() + timedelta(days=payload.expires_in_days) if payload.expires_in_days else None
        )
        link = await self._insert_with_unique_code(target, expires_at)
        # Warm the cache; also overwrites any stale "not found" marker for this code.
        await self._cache_entry(link.code, ResolvedLink.from_link(link))
        return link

    async def _insert_with_unique_code(self, target: str, expires_at: datetime | None) -> Link:
        """Insert with a random code; if UNIQUE(code) rejects it, retry with a new one.

        No "SELECT then INSERT" pre-check: that has a race window between the two
        statements. The database constraint is atomic, so it is the single source of truth
        even when many users create links at the same instant.
        """
        attempts = self._settings.code_max_attempts
        for attempt in range(1, attempts + 1):
            code = self._generate_code()
            try:
                async with self._session.begin():
                    return await self._repo.add(
                        Link(code=code, long_url=target, expires_at=expires_at)
                    )
            except IntegrityError:
                # Transaction already rolled back by the context manager.
                logger.warning("short_code_collision", extra={"attempt": attempt})
        logger.error("short_code_allocation_failed", extra={"attempts": attempts})
        raise CodeGenerationError("Please retry. If this persists, increase CODE_LENGTH.")

    async def resolve(self, code: str) -> ResolvedLink:
        """Hot path for redirects: cache first, database only on a miss."""
        if not is_well_formed(code):
            raise LinkNotFoundError  # junk never reaches the cache or database
        key = cache_key(code)
        cached = await self._cache.get(key)
        if cached == NEGATIVE:
            raise LinkNotFoundError
        if cached is not None:
            entry = ResolvedLink.from_json(cached)
        else:
            link = await self._repo.get_by_code(code)
            if link is None or not link.is_active:
                await self._cache.set(key, NEGATIVE, self._settings.negative_cache_ttl_seconds)
                raise LinkNotFoundError
            entry = ResolvedLink.from_link(link)
            await self._cache_entry(code, entry)
        if entry.is_expired():
            raise LinkExpiredError
        self._clicks.record(entry.link_id)
        return entry

    async def get(self, code: str) -> Link:
        link = await self._repo.get_by_code(code) if is_well_formed(code) else None
        if link is None:
            raise LinkNotFoundError
        return link

    async def deactivate(self, code: str) -> None:
        async with self._session.begin():
            link = await self.get(code)
            link.is_active = False
        await self._cache.set(cache_key(code), NEGATIVE, self._settings.negative_cache_ttl_seconds)

    async def _cache_entry(self, code: str, entry: ResolvedLink) -> None:
        ttl = self._settings.cache_ttl_seconds
        if entry.expires_at is not None:
            ttl = min(ttl, int(entry.expires_at - time.time()))
        if ttl > 0:
            await self._cache.set(cache_key(code), entry.to_json(), ttl)

    def _reject_self_reference(self, target: str) -> None:
        own = urlsplit(self._settings.public_base_url).netloc.lower()
        if urlsplit(target).netloc.lower() == own:
            raise InvalidTargetError("Cannot shorten a link that points to this shortener.")
