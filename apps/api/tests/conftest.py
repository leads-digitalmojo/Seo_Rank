"""Test fixtures.

Database tests run against a LOCAL Postgres only (TEST_DATABASE_URL, default
postgresql://localhost:5432/dhrona_test). The database is dropped and recreated once per
session, bootstrapped with a small Supabase stand-in (sql/supabase_stub.sql), and migrated
with Alembic. Tables are truncated before each test.

Auth is NOT stubbed: tests mint real ES256 tokens with a test key, and the API verifies them
with its normal code, using a JWKS that contains the test public key.
"""

import json
import time
import uuid
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx
import jwt
import psycopg
import pytest
from alembic import command
from alembic.config import Config
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.testclient import TestClient

from app import auth as auth_module
from app.db import get_engine, get_sessionmaker
from app.health import check_db, check_redis
from app.main import create_app
from core.settings import get_settings

API_DIR = Path(__file__).resolve().parents[1]
SUPABASE_URL = "https://test-project.supabase.co"
ISSUER = f"{SUPABASE_URL}/auth/v1"
KID = "test-key-1"
TABLES = [
    "usage_events",
    "org_budget_months",
    "provider_balance_snapshots",
    "org_invitations",
    "projects",
    "org_members",
    "organizations",
    "profiles",
]


# ---------------------------------------------------------------- plain app (no DB)


@pytest.fixture
def client() -> Iterator[TestClient]:
    """App with health dependencies stubbed, for tests that need no database."""
    app = create_app()

    async def up() -> bool:
        return True

    app.dependency_overrides[check_db] = up
    app.dependency_overrides[check_redis] = up
    with TestClient(app) as c:
        yield c


# ---------------------------------------------------------------- database


def _test_db_url() -> str:
    import os

    url = os.environ.get("TEST_DATABASE_URL", "postgresql://localhost:5432/dhrona_test")
    host = urlsplit(url).hostname
    if host not in ("localhost", "127.0.0.1"):
        pytest.exit(f"Refusing to run database tests against non-local host {host!r}", 2)
    return url


@pytest.fixture(scope="session")
def test_db_url() -> str:
    url = _test_db_url()
    parts = urlsplit(url)
    dbname = parts.path.lstrip("/")
    admin_url = parts._replace(path="/postgres").geturl()
    with psycopg.connect(admin_url, autocommit=True) as conn:
        conn.execute(f'DROP DATABASE IF EXISTS "{dbname}" WITH (FORCE)')
        conn.execute(f'CREATE DATABASE "{dbname}"')
    with psycopg.connect(url, autocommit=True) as conn:
        conn.execute((Path(__file__).parent / "sql" / "supabase_stub.sql").read_text())
    cfg = Config(str(API_DIR / "alembic.ini"))
    cfg.attributes["url"] = url
    command.upgrade(cfg, "head")
    return url


@pytest.fixture
def db(test_db_url: str) -> str:
    with psycopg.connect(test_db_url, autocommit=True) as conn:
        conn.execute(f"TRUNCATE {', '.join(TABLES)}, auth.users CASCADE")
    return test_db_url


# ---------------------------------------------------------------- auth


_private_key = ec.generate_private_key(ec.SECP256R1())
_public_jwk = json.loads(jwt.algorithms.ECAlgorithm.to_jwk(_private_key.public_key()))
_public_jwk.update({"kid": KID, "alg": "ES256", "use": "sig"})


def make_token(
    user_id: uuid.UUID, email: str, kid: str = KID, key: Any = None, **overrides: Any
) -> str:
    now = int(time.time())
    claims: dict[str, Any] = {
        "sub": str(user_id),
        "email": email,
        "aud": "authenticated",
        "iss": ISSUER,
        "iat": now,
        "exp": now + 3600,
        "role": "authenticated",
    }
    claims.update(overrides)
    claims = {k: v for k, v in claims.items() if v is not None}  # None removes a claim
    return jwt.encode(claims, key or _private_key, algorithm="ES256", headers={"kid": kid})


@dataclass
class TestUser:
    id: uuid.UUID
    email: str
    token: str

    @property
    def headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}"}


@pytest.fixture
def make_user(db: str) -> Any:
    """Create a Supabase auth user (in the stub auth.users) and a valid token for it."""

    def _make(email: str | None = None) -> TestUser:
        uid = uuid.uuid4()
        mail = email or f"user-{uid.hex[:8]}@example.com"
        with psycopg.connect(db, autocommit=True) as conn:
            conn.execute("INSERT INTO auth.users (id, email) VALUES (%s, %s)", (uid, mail))
        return TestUser(id=uid, email=mail, token=make_token(uid, mail))

    return _make


@pytest.fixture
async def api(db: str, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[httpx.AsyncClient]:
    """Async client for the real app, wired to the local test database."""
    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("DATABASE_URL", db)
    monkeypatch.setenv("SUPABASE_URL", SUPABASE_URL)
    monkeypatch.setenv("APP_BASE_URL", "http://localhost:3000")
    monkeypatch.delenv("ZEPTOMAIL_TOKEN", raising=False)
    for fn in (get_settings, get_engine, get_sessionmaker):
        fn.cache_clear()

    async def fetch() -> dict[str, Any]:
        return {"keys": [_public_jwk]}

    monkeypatch.setattr(auth_module, "jwks_cache", auth_module.JwksCache(fetch=fetch))
    app = create_app()
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        yield client
    engine = get_engine()
    if engine is not None:
        await engine.dispose()
    for fn in (get_settings, get_engine, get_sessionmaker):
        fn.cache_clear()


# ---------------------------------------------------------------- metering


@dataclass
class UsageEnv:
    """A test org (with an owner) and a Meter wired to the test database."""

    db: str
    org_id: uuid.UUID
    owner_id: uuid.UUID
    settings: Any
    sessionmaker: Any
    alerts: list[Any]

    def meter(self) -> Any:
        from core.usage.metering import Meter

        async def record(alert: Any) -> None:
            self.alerts.append(alert)

        return Meter(self.sessionmaker, self.settings, on_alert=record)

    def ctx(self, feature: str = "test") -> Any:
        from core.usage.metering import UsageContext

        return UsageContext(org_id=self.org_id, feature=feature, user_id=self.owner_id)

    def set_budget(self, usd: str) -> None:
        with psycopg.connect(self.db, autocommit=True) as conn:
            conn.execute(
                "UPDATE organizations SET monthly_budget_usd = %s WHERE id = %s",
                (usd, self.org_id),
            )

    def query(self, sql: str, *params: Any) -> list[tuple[Any, ...]]:
        with psycopg.connect(self.db, autocommit=True) as conn:
            return conn.execute(sql, params).fetchall()


def make_test_settings(db: str, **overrides: Any) -> Any:
    from core.settings import Settings

    values: dict[str, Any] = {
        "app_env": "test",
        "database_url": db,
        "dataforseo_login": "test-login",
        "dataforseo_password": "test-password",
        "anthropic_api_key": "test-key",
        "global_monthly_cap_usd": 300,
    }
    values.update(overrides)
    return Settings(**values)


@pytest.fixture
async def usage_env(db: str, make_user: Any) -> AsyncIterator[UsageEnv]:
    from core.db.session import create_engine, make_sessionmaker

    owner = make_user()
    org_id = uuid.uuid4()
    with psycopg.connect(db, autocommit=True) as conn:
        conn.execute("INSERT INTO profiles (id, email) VALUES (%s, %s)", (owner.id, owner.email))
        conn.execute(
            "INSERT INTO organizations (id, name, slug, monthly_budget_usd) "
            "VALUES (%s, 'Metered org', %s, 100)",
            (org_id, f"metered-{org_id.hex[:8]}"),
        )
        conn.execute(
            "INSERT INTO org_members (id, org_id, user_id, role) VALUES (%s, %s, %s, 'owner')",
            (uuid.uuid4(), org_id, owner.id),
        )
    settings = make_test_settings(db)
    engine = create_engine(settings)
    assert engine is not None
    yield UsageEnv(db, org_id, owner.id, settings, make_sessionmaker(engine), [])
    await engine.dispose()
