"""Application settings, read from environment variables only.

Names match infra/.env.example. In development most service credentials are
optional so the app can start before Supabase / DataForSEO / S3 are set up.
In production, `require_production_settings()` fails fast if any are missing.
"""

from functools import lru_cache
from typing import Literal

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

# Settings that must be present when APP_ENV=production.
_REQUIRED_IN_PRODUCTION = (
    "database_url",
    "redis_url",
    "supabase_url",
    "supabase_anon_key",
    "supabase_service_role_key",
    "app_encryption_key",
)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=None, extra="ignore", case_sensitive=False, env_ignore_empty=True
    )

    # General
    app_env: Literal["development", "test", "production"] = "development"
    app_base_url: str = "http://localhost:3000"
    api_base_url: str = "http://localhost:8000/api"
    app_encryption_key: SecretStr | None = None
    cors_allowed_origins: str = "http://localhost:3000"
    enable_api_docs: bool = False

    # Supabase
    supabase_url: str | None = None
    supabase_anon_key: str | None = None
    supabase_service_role_key: SecretStr | None = None
    supabase_jwks_url: str | None = None
    supabase_jwt_audience: str = "authenticated"
    supabase_jwt_secret: SecretStr | None = None
    database_url: SecretStr | None = None
    database_url_direct: SecretStr | None = None
    # Local Postgres used only by the test suite (must be localhost; see apps/api/tests).
    test_database_url: str = "postgresql://localhost:5432/dhrona_test"

    # Redis
    redis_url: str = "redis://localhost:6379/0"

    # DataForSEO
    dataforseo_login: str | None = None
    dataforseo_password: SecretStr | None = None
    dataforseo_mode: Literal["live", "sandbox"] = "live"
    global_monthly_cap_usd: float = 300.0
    default_org_monthly_budget_usd: float = 100.0

    # Anthropic
    anthropic_api_key: SecretStr | None = None
    anthropic_model_default: str = "claude-sonnet-5-5"
    anthropic_model_bulk: str = "claude-haiku-5-5"

    # S3
    aws_region: str = "ap-south-1"
    aws_access_key_id: str | None = None
    aws_secret_access_key: SecretStr | None = None
    s3_bucket: str | None = None

    # ZeptoMail
    zeptomail_api_url: str = "https://api.zeptomail.com/v1.1/email"
    zeptomail_token: SecretStr | None = None
    email_from_address: str = "noreply@example.com"
    email_from_name: str = "Dhrona SEO"
    # Who hears about failed jobs and backups (comma-separated). Unset: logged only.
    ops_alert_email: str = ""

    # Crawler
    crawler_user_agent: str = "DhronaSEOBot/1.0 (+https://seo.example.com/bot)"
    crawler_max_pages_default: int = 500
    crawler_max_pages_hard: int = 5000
    # Extra ports the crawler may use outside production, e.g. "8000,8080" for a local
    # test site. Ignored in production: only 80 and 443 there.
    crawler_dev_ports: str = ""

    @property
    def is_production(self) -> bool:
        return self.app_env == "production"

    @property
    def crawler_extra_ports(self) -> list[int]:
        if self.is_production or not self.crawler_dev_ports.strip():
            return []
        return [int(p) for p in self.crawler_dev_ports.split(",") if p.strip()]

    @property
    def jwks_url(self) -> str | None:
        """SUPABASE_JWKS_URL, or derived from SUPABASE_URL when not set."""
        if self.supabase_jwks_url:
            return self.supabase_jwks_url
        if self.supabase_url:
            return f"{self.supabase_url.rstrip('/')}/auth/v1/.well-known/jwks.json"
        return None

    @property
    def jwt_issuer(self) -> str | None:
        if self.supabase_url:
            return f"{self.supabase_url.rstrip('/')}/auth/v1"
        return None

    @property
    def cors_origins(self) -> list[str]:
        return [o.strip() for o in self.cors_allowed_origins.split(",") if o.strip()]

    def missing_production_settings(self) -> list[str]:
        return [name for name in _REQUIRED_IN_PRODUCTION if not getattr(self, name)]


def require_production_settings(settings: Settings) -> None:
    """Raise at startup if production is missing required configuration."""
    if settings.is_production:
        missing = settings.missing_production_settings()
        if missing:
            names = ", ".join(n.upper() for n in missing)
            raise RuntimeError(f"Missing required settings for production: {names}")


@lru_cache
def get_settings() -> Settings:
    return Settings()
