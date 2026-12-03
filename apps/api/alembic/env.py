"""Alembic environment.

Uses the DIRECT database connection (DATABASE_URL_DIRECT), not the pooler, with the
sync psycopg driver. Tests pass a URL through `config.attributes["url"]`.
Autogenerate only looks at our own tables in the public schema, so it never proposes
changes to Supabase's own schemas (auth, storage, ...).
"""

from typing import Any

from alembic import context
from sqlalchemy import create_engine, pool

from core.db import models  # noqa: F401  (registers tables on Base.metadata)
from core.db.base import Base
from core.settings import get_settings

config = context.config
target_metadata = Base.metadata


def to_psycopg_url(url: str) -> str:
    for prefix in (
        "postgresql+asyncpg://",
        "postgresql+psycopg://",
        "postgres://",
        "postgresql://",
    ):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix) :]
    return url


def database_url() -> str:
    url = config.attributes.get("url")
    if url:
        return to_psycopg_url(str(url))
    direct = get_settings().database_url_direct
    if direct is None:
        raise RuntimeError("DATABASE_URL_DIRECT is not set; cannot run migrations.")
    return to_psycopg_url(direct.get_secret_value())


def include_object(
    obj: Any, name: str | None, type_: str, reflected: bool, compare_to: Any
) -> bool:
    if type_ == "table":
        return obj.schema in (None, "public") and name in target_metadata.tables
    if type_ == "foreign_key_constraint" and obj.referred_table.schema == "auth":
        return False  # profiles.id -> auth.users.id lives only in the migration
    return True


def run_migrations_offline() -> None:
    context.configure(url=database_url(), target_metadata=target_metadata, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    engine = create_engine(database_url(), poolclass=pool.NullPool)
    with engine.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            include_object=include_object,
            include_schemas=False,
        )
        with context.begin_transaction():
            context.run_migrations()
    engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
