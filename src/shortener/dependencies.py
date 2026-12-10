"""Shared FastAPI dependencies."""

from __future__ import annotations

import hashlib
import hmac
from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import Depends, Header, Request
from sqlalchemy.ext.asyncio import AsyncSession

from shortener.exceptions import RateLimitedError, UnauthorizedError
from shortener.links.service import LinkService


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    async with request.app.state.session_factory() as session:
        yield session


SessionDep = Annotated[AsyncSession, Depends(get_session)]


def get_link_service(request: Request, session: SessionDep) -> LinkService:
    state = request.app.state
    return LinkService(session, state.cache, state.generate_code, state.clicks, state.settings)


LinkServiceDep = Annotated[LinkService, Depends(get_link_service)]


async def require_api_key(
    request: Request,
    x_api_key: Annotated[str | None, Header(description="API key (when API_KEYS is set)")] = None,
) -> str:
    """Returns a caller identity used for rate limiting."""
    keys: list[str] = request.app.state.settings.api_key_list
    if not keys:  # open mode (dev / LAN only); production config refuses this
        return f"ip:{request.client.host if request.client else 'unknown'}"
    if x_api_key is None or not any(
        hmac.compare_digest(x_api_key.encode(), key.encode()) for key in keys
    ):
        raise UnauthorizedError
    return "key:" + hashlib.sha256(x_api_key.encode()).hexdigest()[:16]


CallerIdentity = Annotated[str, Depends(require_api_key)]


async def enforce_rate_limit(request: Request, identity: CallerIdentity) -> str:
    result = await request.app.state.rate_limiter.hit(identity)
    if not result.allowed:
        raise RateLimitedError(result.retry_after_seconds)
    return identity


RateLimitedCaller = Annotated[str, Depends(enforce_rate_limit)]
