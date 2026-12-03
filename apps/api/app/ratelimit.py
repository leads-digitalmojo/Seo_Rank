"""Per-user rate limit for paid actions (docs/09: 10 per minute).

A fixed one-minute window counted in Redis. The monthly budget is what protects
the money; this limit stops a stuck script or a double-clicking user from burning
through it in seconds. If Redis is down the request is allowed (and logged):
blocking all research because of a cache outage would be worse, and the budget
check still runs.
"""

import logging
import time
from typing import Annotated, Protocol

import redis.asyncio as aioredis
from fastapi import Depends

from app.auth import CurrentUser
from app.errors import ApiError
from core.settings import get_settings

logger = logging.getLogger(__name__)

PAID_ACTIONS_PER_MINUTE = 10
WINDOW_SECONDS = 60


class RateLimiter(Protocol):
    async def hit(self, key: str, limit: int, window_seconds: int) -> bool:
        """Count one request. False when the key is over its limit for this window."""
        ...


class RedisRateLimiter:
    def __init__(self, url: str) -> None:
        self._redis = aioredis.Redis.from_url(url, socket_connect_timeout=1, socket_timeout=1)

    async def hit(self, key: str, limit: int, window_seconds: int) -> bool:
        window = int(time.time()) // window_seconds
        redis_key = f"ratelimit:{key}:{window}"
        try:
            async with self._redis.pipeline(transaction=True) as pipe:
                pipe.incr(redis_key)
                pipe.expire(redis_key, window_seconds * 2)
                count, _ = await pipe.execute()
        except Exception as exc:  # fail open, see module docstring
            logger.warning("rate limit: redis unavailable (%s); allowing", type(exc).__name__)
            return True
        return int(count) <= limit


_limiter: RateLimiter | None = None


def get_rate_limiter() -> RateLimiter:
    global _limiter
    if _limiter is None:
        _limiter = RedisRateLimiter(get_settings().redis_url)
    return _limiter


RateLimiterDep = Annotated[RateLimiter, Depends(get_rate_limiter)]


async def enforce_paid_limit(limiter: RateLimiter, user: CurrentUser) -> None:
    """Call before a real (not dry-run) paid action."""
    if not await limiter.hit(f"paid:{user.id}", PAID_ACTIONS_PER_MINUTE, WINDOW_SECONDS):
        raise ApiError(429, "rate_limited", "Too many paid requests. Wait a minute and try again.")
