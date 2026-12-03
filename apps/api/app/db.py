"""Database engine and sessions (SQLAlchemy 2, async, asyncpg)."""

from collections.abc import AsyncIterator
from functools import lru_cache

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool

from app.errors import ApiError
from core.settings import get_settings


def to_asyncpg_url(url: str) -> str:
    for prefix in ("postgresql+psycopg://", "postgres://", "postgresql://"):
        if url.startswith(prefix):
            return "postgresql+asyncpg://" + url[len(prefix) :]
    return url


@lru_cache
def get_engine() -> AsyncEngine | None:
    """Return the shared engine, or None when DATABASE_URL is not configured yet."""
    settings = get_settings()
    if settings.database_url is None:
        return None
    return create_async_engine(
        to_asyncpg_url(settings.database_url.get_secret_value()),
        pool_pre_ping=True,
        # Tests open a new event loop per test, so they must not share pooled connections.
        poolclass=NullPool if settings.app_env == "test" else None,
        # Supabase's pooler (port 6543) runs in transaction mode, which does not
        # support prepared statements. Disable asyncpg's statement cache.
        connect_args={"statement_cache_size": 0},
    )


@lru_cache
def get_sessionmaker() -> async_sessionmaker[AsyncSession] | None:
    engine = get_engine()
    if engine is None:
        return None
    return async_sessionmaker(engine, expire_on_commit=False)


async def get_session() -> AsyncIterator[AsyncSession]:
    maker = get_sessionmaker()
    if maker is None:
        raise ApiError(503, "database_unavailable", "The database is not configured")
    async with maker() as session:
        yield session
