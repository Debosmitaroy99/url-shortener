"""Application factory. Run with: uvicorn shortener.main:create_app --factory"""

from __future__ import annotations

import asyncio
import contextlib
import functools
import logging
from collections.abc import AsyncIterator

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from shortener import __version__
from shortener.cache import build_cache
from shortener.clicks import ClickBuffer
from shortener.codes import generate_code
from shortener.config import Settings
from shortener.db import create_engine, create_session_factory
from shortener.exceptions import register_exception_handlers
from shortener.health import router as health_router
from shortener.links.router import api_router, redirect_router
from shortener.logs import configure_logging
from shortener.middleware import install_middleware
from shortener.ratelimit import RateLimiter

logger = logging.getLogger(__name__)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings()
    configure_logging(settings.log_level)

    @contextlib.asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        engine = create_engine(settings)
        session_factory = create_session_factory(engine)
        cache = build_cache(settings)
        clicks = ClickBuffer()

        app.state.settings = settings
        app.state.engine = engine
        app.state.session_factory = session_factory
        app.state.cache = cache
        app.state.generate_code = functools.partial(generate_code, settings.code_length)
        app.state.rate_limiter = RateLimiter(cache, settings.rate_limit_per_minute)
        app.state.clicks = clicks

        flusher = asyncio.create_task(
            clicks.run(session_factory, settings.click_flush_interval_seconds)
        )
        logger.info(
            "startup",
            extra={
                "database_backend": settings.database_backend,
                "cache_backend": cache.backend,
                "auth": "api_keys" if settings.api_key_list else "open",
            },
        )
        if not settings.api_key_list:
            logger.warning("api_keys_not_set_link_creation_is_open")
        try:
            yield
        finally:
            flusher.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await flusher
            await cache.close()
            await engine.dispose()
            logger.info("shutdown")

    app = FastAPI(
        title="URL Shortener",
        version=__version__,
        description="Collision-free short links with caching, rate limiting and click analytics.",
        lifespan=lifespan,
    )
    if settings.cors_origin_list:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors_origin_list,
            allow_methods=["GET", "POST", "DELETE"],
            allow_headers=["Content-Type", "X-API-Key"],
        )
    install_middleware(app, settings)
    register_exception_handlers(app)

    # Order matters: the catch-all "/{code}" redirect route must be registered last.
    app.include_router(health_router)
    app.include_router(api_router)
    app.include_router(redirect_router)
    return app
