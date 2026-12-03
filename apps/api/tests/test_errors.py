import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import BaseModel

from app.errors import ApiError, install_error_handlers
from core import settings as settings_module


def _app() -> FastAPI:
    app = FastAPI()
    install_error_handlers(app)

    class Body(BaseModel):
        seed: str

    @app.get("/boom")
    async def boom() -> None:
        raise ApiError(409, "budget_exceeded", "Monthly budget reached", {"limit_usd": 100})

    @app.post("/echo")
    async def echo(body: Body) -> Body:
        return body

    return app


def test_api_error_shape() -> None:
    res = TestClient(_app()).get("/boom")
    assert res.status_code == 409
    assert res.json() == {
        "error": {
            "code": "budget_exceeded",
            "message": "Monthly budget reached",
            "details": {"limit_usd": 100},
        }
    }


def test_validation_error_shape_does_not_echo_input() -> None:
    res = TestClient(_app()).post("/echo", json={"seed": 123, "secret": "do-not-echo"})
    assert res.status_code == 422
    body = res.json()
    assert body["error"]["code"] == "validation_error"
    assert "do-not-echo" not in res.text


def test_docs_hidden_in_production(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.main import create_app

    monkeypatch.setenv("APP_ENV", "production")
    for name in (
        "DATABASE_URL",
        "SUPABASE_URL",
        "SUPABASE_ANON_KEY",
        "SUPABASE_SERVICE_ROLE_KEY",
        "APP_ENCRYPTION_KEY",
    ):
        monkeypatch.setenv(name, "x")
    settings_module.get_settings.cache_clear()
    try:
        app = create_app()
        assert TestClient(app).get("/api/openapi.json").status_code == 404
    finally:
        settings_module.get_settings.cache_clear()
