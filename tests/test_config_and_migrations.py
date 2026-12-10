from __future__ import annotations

from pathlib import Path

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.migration import MigrationContext
from pydantic import ValidationError
from sqlalchemy import create_engine

from shortener.config import Settings
from shortener.db import Base

ROOT = Path(__file__).resolve().parents[1]


def test_falls_back_to_sqlite_when_database_url_missing(tmp_path: Path) -> None:
    settings = Settings(_env_file=None, database_url=None, sqlite_path=tmp_path / "x.db")
    assert settings.database_backend_url == f"sqlite+aiosqlite:///{(tmp_path / 'x.db').as_posix()}"
    assert Settings(_env_file=None, database_url="").database_backend == "sqlite"


@pytest.mark.parametrize("scheme", ["postgres", "postgresql"])
def test_postgres_url_uses_async_driver(scheme: str) -> None:
    settings = Settings(_env_file=None, database_url=f"{scheme}://u:p@db:5432/app")
    assert settings.database_backend_url == "postgresql+asyncpg://u:p@db:5432/app"
    assert settings.database_backend == "postgresql"


def test_production_requires_api_keys() -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, environment="production")


def test_migrations_match_models(tmp_path: Path) -> None:
    db_file = tmp_path / "migrated.db"
    config = Config(str(ROOT / "alembic.ini"))
    config.attributes["database_url"] = f"sqlite+aiosqlite:///{db_file.as_posix()}"
    config.attributes["configure_logger"] = False
    command.upgrade(config, "head")

    engine = create_engine(f"sqlite:///{db_file.as_posix()}")
    with engine.connect() as connection:
        diff = compare_metadata(MigrationContext.configure(connection), Base.metadata)
    engine.dispose()
    assert diff == []
