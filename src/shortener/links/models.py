from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import BigInteger, Boolean, DateTime, Integer, String, Text, func, text, true
from sqlalchemy.orm import Mapped, mapped_column

from shortener.db import Base

# BIGINT identity on PostgreSQL; INTEGER PRIMARY KEY (rowid alias) on SQLite.
_ID_TYPE = BigInteger().with_variant(Integer(), "sqlite")


def utcnow() -> datetime:
    return datetime.now(UTC)


def as_utc(value: datetime) -> datetime:
    """SQLite returns naive datetimes; all stored values are UTC."""
    return value if value.tzinfo else value.replace(tzinfo=UTC)


class Link(Base):
    __tablename__ = "links"
    # AUTOINCREMENT on SQLite guarantees ids are never reused, even after deletes.
    __table_args__ = {"sqlite_autoincrement": True}  # noqa: RUF012

    id: Mapped[int] = mapped_column(_ID_TYPE, primary_key=True, autoincrement=True)
    # UNIQUE: the database itself guarantees no two links ever share a code.
    code: Mapped[str] = mapped_column(String(16), unique=True, index=True)
    long_url: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=utcnow, server_default=func.now()
    )
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())
    clicks: Mapped[int] = mapped_column(BigInteger, default=0, server_default=text("0"))
