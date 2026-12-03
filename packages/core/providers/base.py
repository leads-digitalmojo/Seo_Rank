"""The SEO data provider interface (docs/06) and its normalized result models.

Methods return our own Pydantic models, never raw vendor JSON. Methods are added
to the interface in the milestone that first uses them:

    M2  keyword_ideas, account_status, estimate
    M3  keyword_metrics, domain_overview
    M4  serp_submit, serp_collect
    M5  lighthouse
    M7+ backlinks_summary, backlinks_list, llm_mentions
"""

from decimal import Decimal
from typing import Protocol

from pydantic import BaseModel


class MonthlySearch(BaseModel):
    year: int
    month: int
    search_volume: int | None


class KeywordIdea(BaseModel):
    keyword: str
    search_volume: int | None = None
    cpc: float | None = None
    competition: float | None = None  # 0 to 1
    competition_level: str | None = None  # LOW / MEDIUM / HIGH
    difficulty: int | None = None  # 0 to 100
    intent: str | None = None  # informational / commercial / transactional / navigational
    monthly_searches: list[MonthlySearch] = []


class KeywordIdeasResult(BaseModel):
    seed: str
    country: str
    language: str
    items: list[KeywordIdea]
    total_count: int | None = None
    cost_usd: Decimal  # what the provider charged for this call


class AccountStatus(BaseModel):
    """Our own account at the provider (free to read)."""

    login: str | None
    balance_usd: Decimal | None
    total_deposited_usd: Decimal | None = None


class SeoDataProvider(Protocol):
    async def keyword_ideas(
        self, seed: str, country: str, language: str, limit: int
    ) -> KeywordIdeasResult: ...

    async def account_status(self) -> AccountStatus: ...

    def estimate(self, operation: str, **params: object) -> Decimal: ...
