"""Paid providers for route handlers.

Routes never call a vendor directly (CLAUDE.md rule 2). They take a factory that
builds a metered provider for one caller, so every call is reserved, made and
settled against that caller's org. Tests replace `get_dataforseo_factory` with one
that serves recorded fixtures.
"""

from collections.abc import Callable
from functools import lru_cache
from typing import Annotated

from fastapi import Depends

from app.db import get_sessionmaker
from app.errors import ApiError
from core.providers.dataforseo.client import DataForSeoClient
from core.providers.dataforseo.provider import DataForSeoProvider
from core.settings import get_settings
from core.usage.alerts import owner_email_alerts
from core.usage.metering import Meter, UsageContext

DataForSeoFactory = Callable[[UsageContext], DataForSeoProvider]


@lru_cache
def get_meter() -> Meter:
    sessionmaker = get_sessionmaker()
    if sessionmaker is None:
        raise ApiError(503, "database_unavailable", "The database is not configured")
    settings = get_settings()
    return Meter(sessionmaker, settings, on_alert=owner_email_alerts(sessionmaker, settings))


def get_dataforseo_factory() -> DataForSeoFactory:
    def build(ctx: UsageContext) -> DataForSeoProvider:
        # A new client per request: its concurrency cap (4) is per instance.
        return DataForSeoProvider(DataForSeoClient(get_settings()), get_meter(), ctx)

    return build


DataForSeoFactoryDep = Annotated[DataForSeoFactory, Depends(get_dataforseo_factory)]
