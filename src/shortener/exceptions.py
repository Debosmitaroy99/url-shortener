"""Domain errors and their mapping to RFC 9457 problem-details responses."""

from __future__ import annotations

import logging

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

logger = logging.getLogger(__name__)


class AppError(Exception):
    status_code = 500
    title = "Internal Server Error"

    def __init__(self, detail: str | None = None, headers: dict[str, str] | None = None) -> None:
        super().__init__(detail or self.title)
        self.detail = detail or self.title
        self.headers = headers or {}


class LinkNotFoundError(AppError):
    status_code = 404
    title = "Link not found"


class LinkExpiredError(AppError):
    status_code = 410
    title = "Link expired"


class InvalidTargetError(AppError):
    status_code = 400
    title = "Invalid target URL"


class UnauthorizedError(AppError):
    status_code = 401
    title = "Missing or invalid API key"

    def __init__(self) -> None:
        super().__init__(headers={"WWW-Authenticate": "ApiKey"})


class RateLimitedError(AppError):
    status_code = 429
    title = "Too many requests"

    def __init__(self, retry_after_seconds: int) -> None:
        super().__init__(
            detail=f"Rate limit exceeded. Retry in {retry_after_seconds} seconds.",
            headers={"Retry-After": str(retry_after_seconds)},
        )


class CodeGenerationError(AppError):
    status_code = 503
    title = "Could not allocate a unique short code"


def problem_response(
    status_code: int,
    title: str,
    detail: str,
    request: Request,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={
            "type": "about:blank",
            "title": title,
            "status": status_code,
            "detail": detail,
            "instance": request.url.path,
        },
        media_type="application/problem+json",
        headers=headers,
    )


async def _handle_app_error(request: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, AppError):  # pragma: no cover - registered for AppError only
        return await _handle_unexpected(request, exc)
    return problem_response(exc.status_code, exc.title, exc.detail, request, exc.headers)


async def _handle_unexpected(request: Request, exc: Exception) -> JSONResponse:
    logger.exception("unhandled_error", exc_info=exc)
    # Never leak internals (stack traces, SQL) to clients.
    return problem_response(500, "Internal Server Error", "An unexpected error occurred.", request)


def register_exception_handlers(app: FastAPI) -> None:
    app.add_exception_handler(AppError, _handle_app_error)
    app.add_exception_handler(Exception, _handle_unexpected)
