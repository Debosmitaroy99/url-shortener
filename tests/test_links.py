from __future__ import annotations

import asyncio
import itertools
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import httpx
from fastapi import FastAPI
from sqlalchemy import update

from shortener.config import Settings
from shortener.links.models import Link
from shortener.links.service import cache_key
from tests.conftest import BASE_URL


async def _create(
    client: httpx.AsyncClient, url: str = "https://example.com/a", **extra: object
) -> dict[str, object]:
    response = await client.post("/api/v1/links", json={"url": url, **extra})
    assert response.status_code == 201, response.text
    data: dict[str, object] = response.json()
    return data


async def test_create_and_redirect(client: httpx.AsyncClient) -> None:
    data = await _create(client, "https://example.com/some/long/path?q=1")
    code = str(data["code"])
    assert len(code) == 7
    assert data["short_url"] == f"{BASE_URL}/{code}"

    response = await client.get(f"/{code}")
    assert response.status_code == 302
    assert response.headers["location"] == "https://example.com/some/long/path?q=1"
    assert response.headers["cache-control"] == "private, no-store"


async def test_redirect_served_from_database_when_cache_is_empty(
    app: FastAPI, client: httpx.AsyncClient
) -> None:
    code = str((await _create(client))["code"])
    await app.state.cache.delete(cache_key(code))
    assert (await client.get(f"/{code}")).status_code == 302


async def test_unknown_and_malformed_codes_return_404(client: httpx.AsyncClient) -> None:
    assert (await client.get("/zzzzzzz")).status_code == 404
    response = await client.get("/bad-code!")
    assert response.status_code == 404
    assert response.headers["content-type"] == "application/problem+json"


async def test_collision_is_retried_with_a_new_code(
    app: FastAPI, client: httpx.AsyncClient
) -> None:
    # Force the generator to hand out a code that already exists, then a fresh one.
    first = str((await _create(client))["code"])
    codes = iter([first, first, "Fresh01"])
    app.state.generate_code = lambda: next(codes)

    second = await _create(client, "https://example.com/b")
    assert second["code"] == "Fresh01"
    assert (await client.get(f"/{first}")).headers["location"] == "https://example.com/a"
    assert (await client.get("/Fresh01")).headers["location"] == "https://example.com/b"


async def test_gives_up_after_max_attempts(app: FastAPI, client: httpx.AsyncClient) -> None:
    taken = str((await _create(client))["code"])
    app.state.generate_code = itertools.repeat(taken).__next__
    response = await client.post("/api/v1/links", json={"url": "https://example.com/c"})
    assert response.status_code == 503


async def test_concurrent_creates_get_unique_codes(client: httpx.AsyncClient) -> None:
    results = await asyncio.gather(
        *(_create(client, f"https://example.com/{i}") for i in range(50))
    )
    codes = [r["code"] for r in results]
    assert len(set(codes)) == 50


async def test_invalid_urls_are_rejected(client: httpx.AsyncClient) -> None:
    for bad in ["not a url", "ftp://example.com/file", "javascript:alert(1)"]:
        response = await client.post("/api/v1/links", json={"url": bad})
        assert response.status_code == 422, bad
    too_long = "https://example.com/" + "a" * 2100
    assert (await client.post("/api/v1/links", json={"url": too_long})).status_code == 422


async def test_self_referencing_link_is_rejected(client: httpx.AsyncClient) -> None:
    response = await client.post("/api/v1/links", json={"url": f"{BASE_URL}/abc1234"})
    assert response.status_code == 400


async def test_expired_link_returns_410(app: FastAPI, client: httpx.AsyncClient) -> None:
    code = str((await _create(client, expires_in_days=1))["code"])
    async with app.state.session_factory() as session, session.begin():
        await session.execute(
            update(Link)
            .where(Link.code == code)
            .values(expires_at=datetime.now(UTC) - timedelta(minutes=1))
        )
    await app.state.cache.delete(cache_key(code))
    assert (await client.get(f"/{code}")).status_code == 410


async def test_disable_link(client: httpx.AsyncClient) -> None:
    code = str((await _create(client))["code"])
    assert (await client.delete(f"/api/v1/links/{code}")).status_code == 204
    assert (await client.get(f"/{code}")).status_code == 404
    stats = (await client.get(f"/api/v1/links/{code}")).json()
    assert stats["is_active"] is False


async def test_clicks_are_counted(app: FastAPI, client: httpx.AsyncClient) -> None:
    code = str((await _create(client))["code"])
    for _ in range(3):
        await client.get(f"/{code}")
    await app.state.clicks.flush(app.state.session_factory)
    stats = (await client.get(f"/api/v1/links/{code}")).json()
    assert stats["clicks"] == 3


async def test_api_key_required(app: FastAPI) -> None:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url=BASE_URL) as anonymous:
        body = {"url": "https://example.com"}
        assert (await anonymous.post("/api/v1/links", json=body)).status_code == 401
        wrong = await anonymous.post("/api/v1/links", json=body, headers={"X-API-Key": "nope"})
        assert wrong.status_code == 401


async def test_rate_limit(make_settings: Callable[..., Settings]) -> None:
    from shortener.main import create_app
    from tests.conftest import API_KEY, _start

    app = create_app(make_settings(rate_limit_per_minute=2))
    async with app.router.lifespan_context(app):
        await _start(app)
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(
            transport=transport, base_url=BASE_URL, headers={"X-API-Key": API_KEY}
        ) as c:
            statuses = [
                (await c.post("/api/v1/links", json={"url": "https://example.com"})).status_code
                for _ in range(3)
            ]
            assert statuses == [201, 201, 429]


async def test_health_ready_and_headers(client: httpx.AsyncClient) -> None:
    assert (await client.get("/health")).json() == {"status": "ok"}
    ready = await client.get("/ready", headers={"X-Request-ID": "abc-123"})
    assert ready.status_code == 200
    assert ready.json()["database"] == "ok"
    assert ready.headers["x-request-id"] == "abc-123"
    assert ready.headers["x-content-type-options"] == "nosniff"
