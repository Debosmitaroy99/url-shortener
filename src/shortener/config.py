"""Application settings, loaded from environment variables (or a local `.env` file)."""

from __future__ import annotations

from pathlib import Path
from typing import Literal, Self

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from shortener.codes import MAX_CODE_LENGTH, MIN_CODE_LENGTH

DEFAULT_SQLITE_PATH = Path("data") / "shortener.db"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    environment: Literal["development", "production", "test"] = "development"
    # Public origin used to build short links, e.g. http://192.168.1.20:8000
    base_url: str = "http://localhost:8000"

    # If DATABASE_URL is missing or empty, the app falls back to SQLite at SQLITE_PATH.
    database_url: str | None = None
    sqlite_path: Path = DEFAULT_SQLITE_PATH

    # If REDIS_URL is missing or empty, an in-process memory cache is used instead.
    redis_url: str | None = None

    # Length of newly generated codes. 7 chars = 62**7 ~= 3.5 trillion combinations.
    code_length: int = Field(default=7, ge=MIN_CODE_LENGTH, le=MAX_CODE_LENGTH)
    # How many fresh codes to try if the UNIQUE constraint rejects a duplicate.
    code_max_attempts: int = Field(default=5, ge=1, le=20)
    # Comma-separated API keys allowed to create/manage links. Empty = open (dev/LAN only).
    api_keys: SecretStr = SecretStr("")

    rate_limit_per_minute: int = Field(default=30, ge=1)
    cache_ttl_seconds: int = Field(default=86_400, ge=1)
    negative_cache_ttl_seconds: int = Field(default=300, ge=1)
    memory_cache_max_entries: int = Field(default=10_000, ge=1)
    click_flush_interval_seconds: float = Field(default=10.0, gt=0)
    cors_origins: str = ""
    log_level: str = "INFO"

    @model_validator(mode="after")
    def _check_safety(self) -> Self:
        if self.environment == "production" and not self.api_key_list:
            raise ValueError("API_KEYS must be set in production")
        return self

    @property
    def uses_default_sqlite(self) -> bool:
        return not self.database_url

    @property
    def database_backend_url(self) -> str:
        """SQLAlchemy async URL. Falls back to SQLite when DATABASE_URL is not provided."""
        if not self.database_url:
            return f"sqlite+aiosqlite:///{self.sqlite_path.as_posix()}"
        url = self.database_url
        # Accept the common `postgres://` / `postgresql://` forms and use the async driver.
        for prefix in ("postgres://", "postgresql://"):
            if url.startswith(prefix):
                return "postgresql+asyncpg://" + url.removeprefix(prefix)
        return url

    @property
    def database_backend(self) -> str:
        return self.database_backend_url.split(":", 1)[0].split("+", 1)[0]

    @property
    def api_key_list(self) -> list[str]:
        return [k.strip() for k in self.api_keys.get_secret_value().split(",") if k.strip()]

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def public_base_url(self) -> str:
        return self.base_url.rstrip("/")
