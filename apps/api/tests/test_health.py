import pytest
from fastapi.testclient import TestClient

from app.health import check_db, check_redis
from app.main import create_app


def test_health_ok_at_root_and_under_api(client: TestClient) -> None:
    for path in ("/health", "/api/health"):
        res = client.get(path)
        assert res.status_code == 200
        assert res.json() == {"status": "ok", "db": True, "redis": True}


def test_health_reports_degraded_without_failing() -> None:
    app = create_app()

    async def down() -> bool:
        return False

    async def up() -> bool:
        return True

    app.dependency_overrides[check_db] = down
    app.dependency_overrides[check_redis] = up
    res = TestClient(app).get("/health")
    assert res.status_code == 200
    assert res.json() == {"status": "degraded", "db": False, "redis": True}


async def test_db_check_is_false_when_not_configured() -> None:
    # No DATABASE_URL in the test environment.
    assert await check_db() is False


def test_unknown_route_uses_error_envelope(client: TestClient) -> None:
    res = client.get("/api/does-not-exist")
    assert res.status_code == 404
    body = res.json()
    assert body["error"]["code"] == "not_found"
    assert set(body["error"]) == {"code", "message", "details"}


def test_docs_available_in_development(client: TestClient) -> None:
    assert client.get("/api/openapi.json").status_code == 200


async def test_db_check_is_false_for_unparseable_url(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.db import get_engine
    from core import settings as settings_module

    monkeypatch.setenv("DATABASE_URL", "not a url")
    settings_module.get_settings.cache_clear()
    get_engine.cache_clear()
    try:
        assert await check_db() is False
    finally:
        settings_module.get_settings.cache_clear()
        get_engine.cache_clear()
