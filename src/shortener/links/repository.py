from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from shortener.links.models import Link


class LinkRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, link: Link) -> Link:
        self._session.add(link)
        await self._session.flush()  # UNIQUE(code) is checked by the database here
        return link

    async def get_by_code(self, code: str) -> Link | None:
        result = await self._session.scalar(select(Link).where(Link.code == code))
        return result
