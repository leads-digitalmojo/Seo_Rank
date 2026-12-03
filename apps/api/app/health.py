"""Health checks. Each check is short and never raises: failure means False."""

import asyncio
import logging
from typing import Annotated

import redis.asyncio as aioredis
from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import text

from app.db import get_engine
from core.settings import get_settings

logger = logging.getLogger(__name__)

CHECK_TIMEOUT_SECONDS = 2.0


async def check_db() -> bool:
    try:
        engine = get_engine()
        if engine is None:
            return False
        async with asyncio.timeout(CHECK_TIMEOUT_SECONDS):
            async with engine.connect() as conn:
                await conn.execute(text("SELECT 1"))
        return True
    except Exception as exc:  # health must not raise
        logger.warning("health: database check failed: %s", type(exc).__name__)
        return False


async def check_redis() -> bool:
    client = aioredis.Redis.from_url(
        get_settings().redis_url,
        socket_connect_timeout=CHECK_TIMEOUT_SECONDS,
        socket_timeout=CHECK_TIMEOUT_SECONDS,
    )
    try:
        async with asyncio.timeout(CHECK_TIMEOUT_SECONDS):
            return bool(await client.ping())
    except Exception as exc:  # health must not raise
        logger.warning("health: redis check failed: %s", type(exc).__name__)
        return False
    finally:
        await client.aclose()


class HealthResponse(BaseModel):
    status: str  # "ok" when every dependency is up, otherwise "degraded"
    db: bool
    redis: bool


router = APIRouter(tags=["health"])


@router.get("/health", response_model=HealthResponse)
async def health(
    db_ok: Annotated[bool, Depends(check_db)],
    redis_ok: Annotated[bool, Depends(check_redis)],
) -> HealthResponse:
    status = "ok" if db_ok and redis_ok else "degraded"
    return HealthResponse(status=status, db=db_ok, redis=redis_ok)
