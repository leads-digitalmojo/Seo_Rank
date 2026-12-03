"""Database engine (SQLAlchemy 2, async, asyncpg)."""

from functools import lru_cache

from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from core.settings import get_settings


@lru_cache
def get_engine() -> AsyncEngine | None:
    """Return the shared engine, or None when DATABASE_URL is not configured yet."""
    url = get_settings().database_url
    if url is None:
        return None
    return create_async_engine(
        url.get_secret_value(),
        pool_pre_ping=True,
        # Supabase's pooler (port 6543) runs in transaction mode, which does not
        # support prepared statements. Disable asyncpg's statement cache.
        connect_args={"statement_cache_size": 0},
    )
