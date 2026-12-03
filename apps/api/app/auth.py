"""Supabase JWT verification (docs/09).

Tokens are checked locally against Supabase's public signing keys (JWKS), so no secret
is needed on the server and Supabase is not called on every request.

- The key is chosen by the token's `kid`. The algorithm comes from that key, never from
  the token header, and only asymmetric algorithms are accepted.
- `exp`, `aud` (SUPABASE_JWT_AUDIENCE) and `iss` ({SUPABASE_URL}/auth/v1) are checked.
- Keys are cached for one hour. An unknown `kid` triggers one refetch (key rotation),
  at most once a minute.
"""

import logging
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Annotated, Any

import httpx
import jwt
from fastapi import Depends, Request
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_session
from app.errors import ApiError
from core.db.models import Profile
from core.settings import get_settings

logger = logging.getLogger(__name__)

ALLOWED_ALGORITHMS = {"ES256", "RS256"}
JWKS_TTL_SECONDS = 3600
MIN_REFETCH_SECONDS = 60

JwksFetcher = Callable[[], Awaitable[dict[str, Any]]]


async def fetch_jwks_over_http() -> dict[str, Any]:
    url = get_settings().jwks_url
    if not url:
        raise ApiError(503, "auth_unavailable", "Sign-in is not configured")
    async with httpx.AsyncClient(timeout=5.0) as client:
        res = await client.get(url)
        res.raise_for_status()
        data: dict[str, Any] = res.json()
        return data


class JwksCache:
    def __init__(self, fetch: JwksFetcher = fetch_jwks_over_http) -> None:
        self._fetch = fetch
        self._keys: dict[str, dict[str, Any]] = {}
        self._fetched_at = 0.0

    async def _refresh(self) -> None:
        data = await self._fetch()
        self._keys = {k["kid"]: k for k in data.get("keys", []) if "kid" in k}
        self._fetched_at = time.monotonic()

    async def get(self, kid: str) -> dict[str, Any] | None:
        age = time.monotonic() - self._fetched_at
        if not self._keys or age > JWKS_TTL_SECONDS:
            await self._refresh()
        elif kid not in self._keys and age > MIN_REFETCH_SECONDS:
            await self._refresh()  # maybe the keys were rotated
        return self._keys.get(kid)


jwks_cache = JwksCache()


def _unauthorized(message: str = "Sign in required") -> ApiError:
    return ApiError(401, "unauthorized", message)


async def verify_token(token: str) -> dict[str, Any]:
    settings = get_settings()
    try:
        header = jwt.get_unverified_header(token)
    except jwt.PyJWTError as exc:
        raise _unauthorized("Invalid token") from exc
    kid = header.get("kid")
    if not isinstance(kid, str):
        raise _unauthorized("Invalid token")
    try:
        jwk = await jwks_cache.get(kid)
    except ApiError:
        raise
    except Exception as exc:
        logger.warning("auth: could not load JWKS: %s", type(exc).__name__)
        raise ApiError(503, "auth_unavailable", "Could not verify sign-in right now") from exc
    if jwk is None:
        raise _unauthorized("Invalid token")
    alg = jwk.get("alg") or ("ES256" if jwk.get("kty") == "EC" else "RS256")
    if alg not in ALLOWED_ALGORITHMS:
        raise _unauthorized("Invalid token")
    try:
        key = jwt.PyJWK(jwk, algorithm=alg).key
        claims: dict[str, Any] = jwt.decode(
            token,
            key=key,
            algorithms=[alg],
            audience=settings.supabase_jwt_audience,
            issuer=settings.jwt_issuer,
            options={"require": ["exp", "sub", "aud", "iss"]},
        )
    except jwt.ExpiredSignatureError as exc:
        raise _unauthorized("Session expired") from exc
    except jwt.PyJWTError as exc:
        raise _unauthorized("Invalid token") from exc
    return claims


@dataclass(frozen=True)
class CurrentUser:
    id: uuid.UUID
    email: str


def _bearer_token(request: Request) -> str:
    header = request.headers.get("Authorization", "")
    scheme, _, token = header.partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise _unauthorized()
    return token.strip()


async def get_verified_claims(request: Request) -> dict[str, Any]:
    return await verify_token(_bearer_token(request))


async def get_current_user(
    # Declared first so the token is checked before a database session is opened.
    claims: Annotated[dict[str, Any], Depends(get_verified_claims)],
    session: Annotated[AsyncSession, Depends(get_session)],
) -> CurrentUser:
    try:
        user_id = uuid.UUID(str(claims["sub"]))
    except ValueError as exc:
        raise _unauthorized("Invalid token") from exc
    email = str(claims.get("email") or "").lower()
    meta = claims.get("user_metadata") or {}
    full_name = meta.get("full_name") or meta.get("name") if isinstance(meta, dict) else None

    # First request from this user: create the profile row.
    existing = await session.scalar(select(Profile).where(Profile.id == user_id))
    if existing is None:
        await session.execute(
            insert(Profile)
            .values(id=user_id, email=email, full_name=full_name)
            .on_conflict_do_nothing(index_elements=[Profile.id])
        )
        await session.commit()
    elif email and existing.email != email:
        existing.email = email
        await session.commit()
    return CurrentUser(id=user_id, email=email)


CurrentUserDep = Annotated[CurrentUser, Depends(get_current_user)]
SessionDep = Annotated[AsyncSession, Depends(get_session)]
