"""Hand work to the worker (Arq on Redis). Tests replace `get_job_queue` with a fake."""

import asyncio
import uuid
from typing import Annotated, Protocol

from arq import create_pool
from arq.connections import ArqRedis, RedisSettings
from fastapi import Depends

from core.settings import get_settings


class JobQueue(Protocol):
    async def enqueue_audit(self, audit_id: uuid.UUID) -> None: ...


class ArqQueue:
    def __init__(self) -> None:
        self._pool: ArqRedis | None = None
        self._lock = asyncio.Lock()

    async def _redis(self) -> ArqRedis:
        async with self._lock:
            if self._pool is None:
                settings = RedisSettings.from_dsn(get_settings().redis_url)
                self._pool = await create_pool(settings)
            return self._pool

    async def enqueue_audit(self, audit_id: uuid.UUID) -> None:
        redis = await self._redis()
        # The job id makes a second enqueue of the same audit a no-op.
        await redis.enqueue_job("run_site_audit", str(audit_id), _job_id=f"audit:{audit_id}")


_queue = ArqQueue()


def get_job_queue() -> JobQueue:
    return _queue


JobQueueDep = Annotated[JobQueue, Depends(get_job_queue)]
