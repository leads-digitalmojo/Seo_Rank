"""Database engine and sessions for the API (engine factory lives in core.db.session)."""

from collections.abc import AsyncIterator
from functools import lru_cache

from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.errors import ApiError
from core.db.session import create_engine, make_sessionmaker, to_asyncpg_url
from core.settings import get_settings

__all__ = ["get_engine", "get_session", "get_sessionmaker", "to_asyncpg_url"]


@lru_cache
def get_engine() -> AsyncEngine | None:
    """Return the shared engine, or None when DATABASE_URL is not configured yet."""
    return create_engine(get_settings())


@lru_cache
def get_sessionmaker() -> async_sessionmaker[AsyncSession] | None:
    engine = get_engine()
    if engine is None:
        return None
    return make_sessionmaker(engine)


async def get_session() -> AsyncIterator[AsyncSession]:
    maker = get_sessionmaker()
    if maker is None:
        raise ApiError(503, "database_unavailable", "The database is not configured")
    async with maker() as session:
        yield session
