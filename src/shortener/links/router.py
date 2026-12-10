from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Request, Response, status
from fastapi.responses import RedirectResponse

from shortener.dependencies import CallerIdentity, LinkServiceDep, RateLimitedCaller
from shortener.links.schemas import LinkCreate, LinkRead, LinkStats

_PROBLEM: dict[str, Any] = {"content": {"application/problem+json": {}}}

api_router = APIRouter(prefix="/api/v1/links", tags=["links"])
redirect_router = APIRouter(tags=["redirect"])


def _base_url(request: Request) -> str:
    return str(request.app.state.settings.public_base_url)


@api_router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    summary="Create a short link",
    responses={400: _PROBLEM, 401: _PROBLEM, 429: _PROBLEM},
)
async def create_link(
    payload: LinkCreate, request: Request, service: LinkServiceDep, _: RateLimitedCaller
) -> LinkRead:
    link = await service.create(payload)
    return LinkRead.from_link(link, _base_url(request))


@api_router.get(
    "/{code}", summary="Get link details and click count", responses={401: _PROBLEM, 404: _PROBLEM}
)
async def get_link(
    code: str, request: Request, service: LinkServiceDep, _: CallerIdentity
) -> LinkStats:
    return LinkStats.from_link(await service.get(code), _base_url(request))


@api_router.delete(
    "/{code}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Disable a link",
    responses={401: _PROBLEM, 404: _PROBLEM},
)
async def disable_link(code: str, service: LinkServiceDep, _: CallerIdentity) -> Response:
    await service.deactivate(code)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@redirect_router.get(
    "/{code}",
    status_code=status.HTTP_302_FOUND,
    response_class=RedirectResponse,
    summary="Follow a short link",
    responses={404: _PROBLEM, 410: _PROBLEM},
)
async def follow_link(code: str, service: LinkServiceDep) -> RedirectResponse:
    entry = await service.resolve(code)
    # 302 + no-store: every visit reaches us, so clicks are counted and disabling is instant.
    return RedirectResponse(
        entry.url, status_code=status.HTTP_302_FOUND, headers={"Cache-Control": "private, no-store"}
    )
