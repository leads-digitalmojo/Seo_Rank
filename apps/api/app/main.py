"""FastAPI application factory.

All product routes live under /api (Caddy forwards /api/* unchanged).
/health is served both at the root (container healthcheck) and at /api/health.
"""

import logging

from fastapi import APIRouter, FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app import health
from app.errors import install_error_handlers
from app.routes import audits, invitations, me, orgs, projects, research, usage
from core.settings import get_settings, require_production_settings

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")


def create_app() -> FastAPI:
    settings = get_settings()
    require_production_settings(settings)

    docs_on = (not settings.is_production) or settings.enable_api_docs
    app = FastAPI(
        title="Dhrona SEO API",
        version="0.1.0",
        docs_url="/api/docs" if docs_on else None,
        openapi_url="/api/openapi.json" if docs_on else None,
        redoc_url=None,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type"],
    )
    install_error_handlers(app)

    api = APIRouter(prefix="/api")
    api.include_router(health.router)
    api.include_router(me.router)
    api.include_router(orgs.router)
    api.include_router(invitations.router)
    api.include_router(projects.router)
    api.include_router(usage.router)
    api.include_router(research.router)
    api.include_router(audits.router)

    app.include_router(health.router)  # root /health for the container healthcheck
    app.include_router(api)
    return app


app = create_app()
