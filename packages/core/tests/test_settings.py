import pytest

from core.settings import Settings, require_production_settings


def test_development_starts_without_credentials() -> None:
    settings = Settings(app_env="development")
    require_production_settings(settings)  # must not raise


def test_production_fails_fast_when_credentials_missing() -> None:
    settings = Settings(app_env="production", database_url=None)
    with pytest.raises(RuntimeError, match="DATABASE_URL"):
        require_production_settings(settings)


def test_secrets_are_not_printed() -> None:
    settings = Settings(dataforseo_password="super-secret-value")
    assert "super-secret-value" not in repr(settings)
    assert "super-secret-value" not in str(settings.model_dump())


def test_cors_origins_parsing() -> None:
    settings = Settings(cors_allowed_origins="https://a.com, https://b.com,")
    assert settings.cors_origins == ["https://a.com", "https://b.com"]


def test_reads_from_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("REDIS_URL", "redis://example:6379/3")
    assert Settings().redis_url == "redis://example:6379/3"


def test_empty_env_values_count_as_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    # .env.example ships keys with empty values; they must not count as configured.
    monkeypatch.setenv("DATABASE_URL", "")
    monkeypatch.setenv("REDIS_URL", "")
    settings = Settings()
    assert settings.database_url is None
    assert settings.redis_url == "redis://localhost:6379/0"
