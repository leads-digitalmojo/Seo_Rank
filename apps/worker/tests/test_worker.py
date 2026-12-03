import pytest

from core import settings as settings_module
from worker.main import WorkerSettings, ping, redis_settings


async def test_ping_job() -> None:
    assert await ping({}) == "pong"


def test_ping_is_registered() -> None:
    assert ping in WorkerSettings.functions


def test_redis_settings_come_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("REDIS_URL", "redis://:pw@cache.internal:6380/2")
    settings_module.get_settings.cache_clear()
    try:
        rs = redis_settings()
        assert (rs.host, rs.port, rs.database, rs.password) == ("cache.internal", 6380, 2, "pw")
    finally:
        settings_module.get_settings.cache_clear()
