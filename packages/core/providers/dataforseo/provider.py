"""DataForSEO implementation of SeoDataProvider (docs/06), metered through core.usage.

Each paid call: estimate (pricing.py) -> reserve (may raise BudgetExceeded, before
any HTTP request) -> call -> settle with DataForSEO's real `cost`.
"""

import logging
import re
from decimal import Decimal
from typing import Any

from core.providers.base import (
    AccountStatus,
    DomainKeyword,
    DomainOverview,
    KeywordIdea,
    KeywordIdeasResult,
    KeywordMetric,
    KeywordMetricsResult,
    MonthlySearch,
)
from core.providers.dataforseo import pricing
from core.providers.dataforseo.client import (
    NO_RESULTS,
    OK,
    PROVIDER,
    CallFailed,
    CallResult,
    DataForSeoClient,
    classify,
)
from core.providers.dataforseo.locations import labs_language, location_code
from core.providers.errors import BudgetExceeded, ProviderRequestInvalid, ProviderUnavailable
from core.usage.metering import Meter, UsageContext, to_usd

logger = logging.getLogger(__name__)

KEYWORD_IDEAS_PATH = "/v3/dataforseo_labs/google/keyword_ideas/live"
DOMAIN_RANK_OVERVIEW_PATH = "/v3/dataforseo_labs/google/domain_rank_overview/live"
RANKED_KEYWORDS_PATH = "/v3/dataforseo_labs/google/ranked_keywords/live"
ADS_SEARCH_VOLUME_PATH = "/v3/keywords_data/google_ads/search_volume/live"
USER_DATA_PATH = "/v3/appendix/user_data"
MAX_KEYWORD_IDEAS = 1000
MAX_TOP_KEYWORDS = 1000

# Google Ads fails a whole search_volume request when one keyword is longer than
# 80 characters, has more than 10 words, or contains one of these symbols or an emoji.
ADS_MAX_KEYWORD_CHARS = 80
ADS_MAX_KEYWORD_WORDS = 10
_ADS_BAD_CHARS = re.compile(r"[!@%,*(){}<>|^~;=?`]|[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F]")
# Languages Google Ads accepts (from the free GET /v3/keywords_data/google_ads/languages;
# list as published in OpenSEO, checked 2026-11-13). Some use other codes than Labs.
ADS_LANGUAGES = set(
    "ar bn bg ca zh_CN zh_TW hr cs da nl en et fa fi fr de el iw hi hu is id it ja ko lv lt "
    "ms no pl pt ro ru sr sk sl es sv tl ta te th tr uk ur vi".split()
)
ADS_LANGUAGE_ALIASES = {"nb": "no", "he": "iw", "zh-cn": "zh_CN", "zh-tw": "zh_TW"}


def is_ads_keyword(keyword: str) -> bool:
    """Whether Google Ads search_volume accepts this keyword text."""
    return (
        0 < len(keyword) <= ADS_MAX_KEYWORD_CHARS
        and len(keyword.split()) <= ADS_MAX_KEYWORD_WORDS
        and not _ADS_BAD_CHARS.search(keyword)
    )


def ads_language(language: str) -> str | None:
    """The code to send Google Ads, or None for a language it does not have.
    Without a language Google Ads returns the same volumes as for English."""
    code = ADS_LANGUAGE_ALIASES.get(language.lower(), language.lower())
    return code if code in ADS_LANGUAGES else None


def bare_domain(domain: str) -> str:
    """Labs wants a domain without scheme or www: 'www.example.com' -> 'example.com'."""
    domain = domain.strip().lower().rstrip(".")
    return domain[4:] if domain.startswith("www.") else domain


class DataForSeoProvider:
    """One instance per request or job: it carries who the calls are for."""

    def __init__(self, client: DataForSeoClient, meter: Meter, ctx: UsageContext) -> None:
        self.client = client
        self.meter = meter
        self.ctx = ctx

    def estimate(self, operation: str, **params: Any) -> Decimal:
        return pricing.estimate(operation, **params)

    # ------------------------------------------------------------------ free calls

    async def account_status(self) -> AccountStatus:
        """Balance and login from the free appendix endpoint. Not metered (costs nothing)."""
        try:
            result = await self.client.get(USER_DATA_PATH)
        except CallFailed as failed:
            raise failed.error from failed
        task = _first_task(result.body)
        info = (task.get("result") or [{}])[0] or {}
        money = info.get("money") or {}
        balance = money.get("balance")
        total = money.get("total")
        return AccountStatus(
            login=info.get("login"),
            balance_usd=to_usd(balance) if balance is not None else None,
            total_deposited_usd=to_usd(total) if total is not None else None,
        )

    # ------------------------------------------------------------------ paid calls

    async def keyword_ideas(
        self, seed: str, country: str, language: str, limit: int
    ) -> KeywordIdeasResult:
        seed = seed.strip()
        if not seed:
            raise ProviderRequestInvalid("Enter a seed keyword", provider=PROVIDER)
        limit = max(1, min(limit, MAX_KEYWORD_IDEAS))
        market = _labs_market(country, language)

        task_payload = {
            "keywords": [seed],
            **market,
            "limit": limit,
            "include_clickstream_data": False,
            "include_serp_info": False,
            "ignore_synonyms": False,
            "closely_variants": False,
        }
        estimate = pricing.estimate("keyword_ideas", limit=limit)
        task, cost = await self._metered_post(
            "keyword_ideas", KEYWORD_IDEAS_PATH, task_payload, estimate
        )
        result = (task.get("result") or [{}])[0] or {}
        items = [_keyword_idea(item) for item in (result.get("items") or [])]
        return KeywordIdeasResult(
            seed=seed,
            country=country.upper(),
            language=language.lower(),
            items=[i for i in items if i is not None],
            total_count=result.get("total_count"),
            cost_usd=cost,
        )

    async def keyword_metrics(
        self, keywords: list[str], country: str, language: str
    ) -> KeywordMetricsResult:
        """Google Ads search volume for up to 1,000 keywords (one flat-priced request)."""
        seen: set[str] = set()
        sendable: list[str] = []
        skipped: list[str] = []
        for raw in keywords:
            keyword = " ".join(raw.split()).lower()
            if not keyword or keyword in seen:
                continue
            seen.add(keyword)
            (sendable if is_ads_keyword(keyword) else skipped).append(keyword)
        if len(sendable) > pricing.GOOGLE_ADS_MAX_KEYWORDS:
            raise ProviderRequestInvalid(
                f"At most {pricing.GOOGLE_ADS_MAX_KEYWORDS} keywords per request",
                provider=PROVIDER,
            )
        if not sendable:
            return KeywordMetricsResult(items=[], skipped=skipped, cost_usd=Decimal(0))

        try:
            location = location_code(country)
        except ValueError as exc:
            raise ProviderRequestInvalid(str(exc), provider=PROVIDER) from exc
        task_payload: dict[str, Any] = {"keywords": sendable, "location_code": location}
        language_code = ads_language(language)
        if language_code:
            task_payload["language_code"] = language_code
        estimate = pricing.estimate("keyword_metrics", keywords=sendable)
        task, cost = await self._metered_post(
            "keyword_metrics", ADS_SEARCH_VOLUME_PATH, task_payload, estimate
        )
        # Keywords Data returns the keyword items directly in `result` (no `items`).
        items = [_keyword_metric(item) for item in (task.get("result") or [])]
        return KeywordMetricsResult(
            items=[i for i in items if i is not None], skipped=skipped, cost_usd=cost
        )

    async def domain_overview(
        self, domain: str, country: str, language: str, top_limit: int
    ) -> DomainOverview:
        """Traffic totals (domain_rank_overview), then the top organic keywords
        (ranked_keywords). Two Labs requests; the second is skipped when the domain
        has no organic keywords, since it would cost a request and return nothing."""
        target = bare_domain(domain)
        if not target:
            raise ProviderRequestInvalid("Enter a domain", provider=PROVIDER)
        market = _labs_market(country, language)
        top_limit = max(0, min(top_limit, MAX_TOP_KEYWORDS))
        # Refuse up front when both calls together do not fit the budget.
        await self.meter.check(self.ctx, pricing.estimate("domain_overview", limit=top_limit))

        task, cost = await self._metered_post(
            "domain_rank_overview",
            DOMAIN_RANK_OVERVIEW_PATH,
            {"target": target, **market, "limit": 1},
            pricing.estimate("domain_rank_overview"),
        )
        result = (task.get("result") or [{}])[0] or {}
        metrics = ((result.get("items") or [{}])[0] or {}).get("metrics") or {}
        organic = metrics.get("organic") or {}
        paid = metrics.get("paid") or {}
        overview = DomainOverview(
            domain=target,
            country=country.upper(),
            language=language.lower(),
            organic_traffic=organic.get("etv"),
            organic_keywords=organic.get("count"),
            paid_traffic=paid.get("etv"),
            paid_keywords=paid.get("count"),
            positions={
                k: int(v) for k, v in organic.items() if k.startswith("pos_") and v is not None
            },
            has_data=bool(organic.get("count")),
            cost_usd=cost,
        )
        if not overview.has_data or top_limit == 0:
            return overview

        try:
            task, ranked_cost = await self._metered_post(
                "ranked_keywords",
                RANKED_KEYWORDS_PATH,
                {
                    "target": target,
                    **market,
                    "limit": top_limit,
                    "item_types": ["organic"],
                    "order_by": ["ranked_serp_element.serp_item.etv,desc"],
                },
                pricing.estimate("ranked_keywords", limit=top_limit),
            )
        except BudgetExceeded:
            # Someone else spent the headroom between our check and this call. Keep
            # the overview we paid for instead of failing the whole request.
            overview.note = "Top keywords were skipped: the monthly budget ran out."
            return overview
        result = (task.get("result") or [{}])[0] or {}
        keywords = [_domain_keyword(item) for item in (result.get("items") or [])]
        overview.top_keywords = [k for k in keywords if k is not None]
        overview.cost_usd = cost + ranked_cost
        return overview

    async def _metered_post(
        self,
        operation: str,
        path: str,
        task_payload: dict[str, Any],
        estimate: Decimal,
        *,
        retry: bool = True,
    ) -> tuple[dict[str, Any], Decimal]:
        """Run one single-task live call through the meter. Returns (task, cost)."""
        reservation = await self.meter.reserve(
            self.ctx, PROVIDER, path, estimate, units={"operation": operation}
        )
        try:
            result = await self.client.post(path, [task_payload], retry=retry)
        except CallFailed as failed:
            units: dict[str, object] = {"attempts": [a.as_dict() for a in failed.attempts]}
            message = f"{type(failed.error).__name__}: {failed.error.detail or failed.error}"
            if failed.billable:
                await self.meter.settle_failed(reservation, message, failed.cost_usd, units)
            else:
                await self.meter.release(reservation, message, units)
            raise failed.error from failed
        except BaseException:
            # Unexpected (our bug, cancellation): we cannot know if it was billed.
            await self.meter.settle_failed(reservation, "unexpected error during call")
            raise

        try:
            task = _first_task(result.body)
        except ProviderUnavailable as exc:
            # DataForSEO answered 20000 but with no task: settle on the cost it reported,
            # so the reservation does not sit open until the sweeper finds it.
            await self.meter.settle_failed(reservation, str(exc), result.cost_usd)
            raise
        units = _units(result, task)
        task_status = task.get("status_code")
        task_cost = to_usd(task.get("cost") or 0)
        cost = result.cost_usd or task_cost

        if task_status == OK or _is_no_results(task):
            await self.meter.settle(reservation, cost, units, request_id=task.get("id"))
            return task, cost

        error, _ = classify(task_status, str(task.get("status_message") or ""))
        message = f"task {task_status}: {task.get('status_message')}"
        if cost > 0:
            await self.meter.settle_failed(reservation, message, cost, units, task.get("id"))
        else:
            await self.meter.release(reservation, message, units)
        logger.warning("DataForSEO task failed on %s: %s", path, message)
        raise error


def _labs_market(country: str, language: str) -> dict[str, Any]:
    """location_code and language_code for a Labs country and language, or a 422 error."""
    try:
        return {
            "location_code": location_code(country),
            "language_code": labs_language(country, language),
        }
    except ValueError as exc:
        raise ProviderRequestInvalid(str(exc), provider=PROVIDER) from exc


def _first_task(body: dict[str, Any]) -> dict[str, Any]:
    tasks = body.get("tasks") or []
    if not tasks or not isinstance(tasks[0], dict):
        raise ProviderUnavailable("DataForSEO returned no task", provider=PROVIDER)
    task: dict[str, Any] = tasks[0]
    return task


def _is_no_results(task: dict[str, Any]) -> bool:
    """'No Search Results' is an empty success, not a failure."""
    message = str(task.get("status_message") or "").lower()
    return task.get("status_code") == NO_RESULTS or "no search results" in message


def _units(result: CallResult, task: dict[str, Any]) -> dict[str, object]:
    """Trimmed facts for usage_events.units. Never the raw payload."""
    return {
        "path": "/".join(task.get("path") or []),
        "task_status": task.get("status_code"),
        "result_count": task.get("result_count"),
        "cost": float(result.cost_usd),
        "attempts": [a.as_dict() for a in result.attempts],
    }


def _monthly(rows: object) -> list[MonthlySearch]:
    return [
        MonthlySearch(year=m["year"], month=m["month"], search_volume=m.get("search_volume"))
        for m in (rows if isinstance(rows, list) else [])
        if isinstance(m, dict) and m.get("year") and m.get("month")
    ]


def _keyword_metric(item: dict[str, Any]) -> KeywordMetric | None:
    keyword = item.get("keyword")
    if not keyword:
        return None
    index = item.get("competition_index")
    return KeywordMetric(
        keyword=keyword,
        search_volume=item.get("search_volume"),
        cpc=item.get("cpc"),
        competition=index / 100 if isinstance(index, int | float) else None,
        competition_level=item.get("competition"),  # Google Ads: "LOW" / "MEDIUM" / "HIGH"
        monthly_searches=_monthly(item.get("monthly_searches")),
    )


def _domain_keyword(item: dict[str, Any]) -> DomainKeyword | None:
    data = item.get("keyword_data") or {}
    keyword = data.get("keyword")
    if not keyword:
        return None
    info = data.get("keyword_info") or {}
    props = data.get("keyword_properties") or {}
    serp = (item.get("ranked_serp_element") or {}).get("serp_item") or {}
    return DomainKeyword(
        keyword=keyword,
        position=serp.get("rank_absolute"),
        url=serp.get("url"),
        search_volume=info.get("search_volume"),
        traffic=serp.get("etv"),
        cpc=info.get("cpc"),
        difficulty=props.get("keyword_difficulty"),
    )


def _keyword_idea(item: dict[str, Any]) -> KeywordIdea | None:
    keyword = item.get("keyword")
    if not keyword:
        return None
    info = item.get("keyword_info") or {}
    props = item.get("keyword_properties") or {}
    intent = (item.get("search_intent_info") or {}).get("main_intent")
    monthly = _monthly(info.get("monthly_searches"))
    return KeywordIdea(
        keyword=keyword,
        search_volume=info.get("search_volume"),
        cpc=info.get("cpc"),
        competition=info.get("competition"),
        competition_level=info.get("competition_level"),
        difficulty=props.get("keyword_difficulty"),
        intent=intent,
        monthly_searches=monthly,
    )
