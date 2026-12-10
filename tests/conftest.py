"""Test fixtures.

By default tests run against a throwaway SQLite file and the in-memory cache.
Set TEST_DATABASE_URL / TEST_REDIS_URL (as CI does) to run the same suite against
PostgreSQL and Redis.
"""

from __future__ import annotations

import os
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from pydantic import SecretStr

from shortener.config import Settings
from shortener.db import Base
from shortener.main import create_app

API_KEY = "test-key"
BASE_URL = "http://short.test"


@pytest.fixture
def make_settings(tmp_path: Path) -> Callable[..., Settings]:
    def _make(**overrides: Any) -> Settings:
        values: dict[str, Any] = {
            "environment": "test",
            "base_url": BASE_URL,
            "database_url": os.getenv("TEST_DATABASE_URL") or None,
            "sqlite_path": tmp_path / "test.db",
            "redis_url": os.getenv("TEST_REDIS_URL") or None,
            "api_keys": SecretStr(API_KEY),
            "rate_limit_per_minute": 1000,
            "click_flush_interval_seconds": 3600,  # tests flush explicitly
            "log_level": "WARNING",
        }
        values.update(overrides)
        return Settings(_env_file=None, **values)

    return _make


@pytest.fixture
def settings(make_settings: Callable[..., Settings]) -> Settings:
    return make_settings()


async def _start(app: FastAPI) -> None:
    async with app.state.engine.begin() as conn:
        await conn.run_sync(Base.metadata.drop_all)
        await conn.run_sync(Base.metadata.create_all)
    if app.state.cache.backend == "redis":
        await app.state.cache._client.flushdb()


@pytest.fixture
async def app(settings: Settings) -> AsyncIterator[FastAPI]:
    application = create_app(settings)
    async with application.router.lifespan_context(application):
        await _start(application)
        yield application


@pytest.fixture
async def client(app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport, base_url=BASE_URL, headers={"X-API-Key": API_KEY}
    ) as c:
        yield c
