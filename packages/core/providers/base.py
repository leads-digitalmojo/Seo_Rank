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
from typing import Any, Protocol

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


class KeywordMetric(BaseModel):
    """Google Ads volume for one keyword (Keywords Data search_volume)."""

    keyword: str
    search_volume: int | None = None
    cpc: float | None = None
    competition: float | None = None  # 0 to 1 (Google Ads' 0-100 index / 100)
    competition_level: str | None = None  # LOW / MEDIUM / HIGH
    monthly_searches: list[MonthlySearch] = []


class KeywordMetricsResult(BaseModel):
    items: list[KeywordMetric]
    # Keywords not sent because Google Ads rejects them (too long, too many words,
    # symbols or emoji). One such keyword would fail the whole request.
    skipped: list[str] = []
    cost_usd: Decimal


class DomainKeyword(BaseModel):
    """A keyword the domain ranks for in Google's organic results."""

    keyword: str
    position: int | None = None
    url: str | None = None
    search_volume: int | None = None
    traffic: float | None = None  # estimated monthly visits from this keyword
    cpc: float | None = None
    difficulty: int | None = None


class DomainOverview(BaseModel):
    domain: str
    country: str
    language: str
    organic_traffic: float | None = None  # estimated monthly visits (DataForSEO "etv")
    organic_keywords: int | None = None
    paid_traffic: float | None = None
    paid_keywords: int | None = None
    # Organic keyword counts by position bucket: pos_1, pos_2_3, pos_4_10, ...
    positions: dict[str, int] = {}
    top_keywords: list[DomainKeyword] = []
    has_data: bool = False
    # Set when the top keywords could not be fetched (for example the budget ran out
    # after the overview call). The overview numbers above are still valid.
    note: str | None = None
    cost_usd: Decimal


class SerpTask(BaseModel):
    """One Google organic search to queue. `tag` comes back with the result."""

    tag: str
    keyword: str
    device: str = "desktop"  # desktop / mobile


class SubmittedTask(BaseModel):
    tag: str
    task_id: str | None = None  # None when DataForSEO rejected this task
    error: str | None = None


class SerpSubmitResult(BaseModel):
    tasks: list[SubmittedTask]
    cost_usd: Decimal


class SerpItem(BaseModel):
    type: str  # organic, paid, local_pack, people_also_ask, ...
    rank_group: int | None = None  # position among results of the same type
    rank_absolute: int | None = None  # position counting every element on the page
    domain: str | None = None
    url: str | None = None


class SerpResult(BaseModel):
    status: str  # pending / done / failed
    items: list[SerpItem] = []
    message: str | None = None


class LighthouseResult(BaseModel):
    """Lighthouse category scores, 0 to 100 (None when Lighthouse could not score it)."""

    url: str
    performance: int | None = None
    seo: int | None = None
    accessibility: int | None = None
    best_practices: int | None = None
    cost_usd: Decimal
    raw: dict[str, Any] = {}  # the full Lighthouse report, stored as a file


class AccountStatus(BaseModel):
    """Our own account at the provider (free to read)."""

    login: str | None
    balance_usd: Decimal | None
    total_deposited_usd: Decimal | None = None


class SeoDataProvider(Protocol):
    async def keyword_ideas(
        self, seed: str, country: str, language: str, limit: int
    ) -> KeywordIdeasResult: ...

    async def keyword_metrics(
        self, keywords: list[str], country: str, language: str
    ) -> KeywordMetricsResult: ...

    async def domain_overview(
        self, domain: str, country: str, language: str, top_limit: int
    ) -> DomainOverview: ...

    async def serp_submit(
        self, tasks: list[SerpTask], country: str, language: str, depth: int
    ) -> SerpSubmitResult: ...

    async def serp_collect(self, task_id: str) -> SerpResult: ...

    async def lighthouse(self, url: str, mobile: bool = False) -> LighthouseResult: ...

    async def account_status(self) -> AccountStatus: ...

    def estimate(self, operation: str, **params: object) -> Decimal: ...
