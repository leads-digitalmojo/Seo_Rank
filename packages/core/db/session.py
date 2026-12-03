"""Async engine factory shared by the API and the worker (SQLAlchemy 2, asyncpg)."""

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool

from core.settings import Settings


def to_asyncpg_url(url: str) -> str:
    for prefix in ("postgresql+psycopg://", "postgres://", "postgresql://"):
        if url.startswith(prefix):
            return "postgresql+asyncpg://" + url[len(prefix) :]
    return url


def create_engine(settings: Settings) -> AsyncEngine | None:
    """Engine for DATABASE_URL, or None when it is not configured yet."""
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


def make_sessionmaker(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False)
