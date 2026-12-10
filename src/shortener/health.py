from __future__ import annotations

import logging

from fastapi import APIRouter, Request, Response, status
from sqlalchemy import text

logger = logging.getLogger(__name__)
router = APIRouter(tags=["health"])


@router.get("/health", summary="Liveness probe")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/ready", summary="Readiness probe (checks database and cache)")
async def ready(request: Request, response: Response) -> dict[str, str]:
    state = request.app.state
    result = {
        "status": "ok",
        "database_backend": state.settings.database_backend,
        "database": "ok",
        "cache_backend": state.cache.backend,
        "cache": "ok",
    }
    try:
        async with state.session_factory() as session:
            await session.execute(text("SELECT 1"))
    except Exception:
        logger.exception("readiness_database_failed")
        result["database"] = result["status"] = "unavailable"
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    if not await state.cache.ping():
        # Not fatal: requests fall back to the database while the cache is down.
        result["cache"] = "degraded"
    return result
