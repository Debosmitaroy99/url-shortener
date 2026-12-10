from __future__ import annotations

from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, Field, HttpUrl, UrlConstraints

from shortener.links.models import Link, as_utc

MAX_URL_LENGTH = 2048

TargetUrl = Annotated[
    HttpUrl, UrlConstraints(max_length=MAX_URL_LENGTH, allowed_schemes=["http", "https"])
]


class LinkCreate(BaseModel):
    url: TargetUrl = Field(description="The long URL to shorten (http or https).")
    expires_in_days: Annotated[int | None, Field(ge=1, le=3650)] = Field(
        default=None, description="Optional lifetime. Omit for a link that never expires."
    )


class LinkRead(BaseModel):
    code: str
    short_url: str
    long_url: str
    created_at: datetime
    expires_at: datetime | None

    @classmethod
    def from_link(cls, link: Link, base_url: str) -> LinkRead:
        return cls(
            code=link.code,
            short_url=f"{base_url}/{link.code}",
            long_url=link.long_url,
            created_at=as_utc(link.created_at),
            expires_at=as_utc(link.expires_at) if link.expires_at else None,
        )


class LinkStats(LinkRead):
    clicks: int
    is_active: bool

    @classmethod
    def from_link(cls, link: Link, base_url: str) -> LinkStats:
        base = LinkRead.from_link(link, base_url)
        return cls(**base.model_dump(), clicks=link.clicks, is_active=link.is_active)
