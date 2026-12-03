import time

import httpx
import jwt
from cryptography.hazmat.primitives.asymmetric import ec

from .conftest import make_token


async def test_me_creates_profile_and_lists_no_orgs(api: httpx.AsyncClient, make_user) -> None:
    user = make_user("Alice@Example.com")
    res = await api.get("/api/me", headers=user.headers)
    assert res.status_code == 200, res.text
    body = res.json()
    assert body["user"]["id"] == str(user.id)
    assert body["user"]["email"] == "alice@example.com"
    assert body["organizations"] == []


async def test_missing_token_is_401(api: httpx.AsyncClient) -> None:
    res = await api.get("/api/me")
    assert res.status_code == 401
    assert res.json()["error"]["code"] == "unauthorized"


async def test_non_bearer_scheme_is_401(api: httpx.AsyncClient, make_user) -> None:
    user = make_user()
    res = await api.get("/api/me", headers={"Authorization": f"Basic {user.token}"})
    assert res.status_code == 401


async def test_expired_token_is_401(api: httpx.AsyncClient, make_user) -> None:
    user = make_user()
    token = make_token(user.id, user.email, exp=int(time.time()) - 10)
    res = await api.get("/api/me", headers={"Authorization": f"Bearer {token}"})
    assert res.status_code == 401
    assert res.json()["error"]["message"] == "Session expired"


async def test_wrong_issuer_is_401(api: httpx.AsyncClient, make_user) -> None:
    user = make_user()
    token = make_token(user.id, user.email, iss="https://evil.supabase.co/auth/v1")
    assert (
        await api.get("/api/me", headers={"Authorization": f"Bearer {token}"})
    ).status_code == 401


async def test_wrong_audience_is_401(api: httpx.AsyncClient, make_user) -> None:
    user = make_user()
    token = make_token(user.id, user.email, aud="anon")
    assert (
        await api.get("/api/me", headers={"Authorization": f"Bearer {token}"})
    ).status_code == 401


async def test_missing_exp_is_401(api: httpx.AsyncClient, make_user) -> None:
    user = make_user()
    token = make_token(user.id, user.email, exp=None)
    assert (
        await api.get("/api/me", headers={"Authorization": f"Bearer {token}"})
    ).status_code == 401


async def test_token_signed_by_another_key_is_401(api: httpx.AsyncClient, make_user) -> None:
    user = make_user()
    other_key = ec.generate_private_key(ec.SECP256R1())
    token = make_token(user.id, user.email, key=other_key)
    assert (
        await api.get("/api/me", headers={"Authorization": f"Bearer {token}"})
    ).status_code == 401


async def test_unknown_kid_is_401(api: httpx.AsyncClient, make_user) -> None:
    user = make_user()
    token = make_token(user.id, user.email, kid="not-a-real-kid")
    assert (
        await api.get("/api/me", headers={"Authorization": f"Bearer {token}"})
    ).status_code == 401


async def test_hs256_token_is_rejected(api: httpx.AsyncClient, make_user) -> None:
    """Algorithm confusion: an HS256 token must not be accepted even with a valid kid."""
    user = make_user()
    now = int(time.time())
    claims = {
        "sub": str(user.id),
        "aud": "authenticated",
        "iss": "https://test-project.supabase.co/auth/v1",
        "exp": now + 60,
    }
    token = jwt.encode(claims, "x" * 32, algorithm="HS256", headers={"kid": "test-key-1"})
    assert (
        await api.get("/api/me", headers={"Authorization": f"Bearer {token}"})
    ).status_code == 401


async def test_garbage_token_is_401(api: httpx.AsyncClient) -> None:
    res = await api.get("/api/me", headers={"Authorization": "Bearer not.a.jwt"})
    assert res.status_code == 401


async def test_non_uuid_sub_is_401(api: httpx.AsyncClient, make_user) -> None:
    user = make_user()
    token = make_token(user.id, user.email, sub="not-a-uuid")
    assert (
        await api.get("/api/me", headers={"Authorization": f"Bearer {token}"})
    ).status_code == 401


async def test_jwks_refetched_once_for_unknown_kid() -> None:
    from app.auth import JwksCache

    calls = 0

    async def fetch():
        nonlocal calls
        calls += 1
        return {"keys": [{"kid": "a", "kty": "EC"}]}

    cache = JwksCache(fetch=fetch)
    assert await cache.get("a") is not None
    assert calls == 1
    # Unknown kid right after a fetch: no refetch (rate-limited).
    assert await cache.get("b") is None
    assert calls == 1
    # After the minimum interval, an unknown kid triggers one refetch.
    cache._fetched_at -= 120
    assert await cache.get("b") is None
    assert calls == 2


async def test_auth_checked_before_database(monkeypatch) -> None:
    """Without a token, callers get 401 even when the database is unavailable."""
    import httpx as _httpx

    from app.main import create_app
    from core import settings as settings_module

    monkeypatch.delenv("DATABASE_URL", raising=False)
    settings_module.get_settings.cache_clear()
    from app.db import get_engine, get_sessionmaker

    get_engine.cache_clear()
    get_sessionmaker.cache_clear()
    transport = _httpx.ASGITransport(app=create_app())
    async with _httpx.AsyncClient(transport=transport, base_url="http://t") as client:
        res = await client.get("/api/me")
    assert res.status_code == 401
    settings_module.get_settings.cache_clear()
