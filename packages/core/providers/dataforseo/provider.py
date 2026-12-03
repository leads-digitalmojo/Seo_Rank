"""DataForSEO implementation of SeoDataProvider (docs/06), metered through core.usage.

Each paid call: estimate (pricing.py) -> reserve (may raise BudgetExceeded, before
any HTTP request) -> call -> settle with DataForSEO's real `cost`.
"""

import logging
import re
from decimal import Decimal
from typing import Any
from urllib.parse import urlsplit

from core.providers.base import (
    AccountStatus,
    DomainKeyword,
    DomainOverview,
    KeywordIdea,
    KeywordIdeasResult,
    KeywordMetric,
    KeywordMetricsResult,
    LighthouseResult,
    MonthlySearch,
    SerpItem,
    SerpResult,
    SerpSubmitResult,
    SerpTask,
    SubmittedTask,
)
from core.providers.dataforseo import pricing
from core.providers.dataforseo.client import (
    NO_RESULTS,
    OK,
    PROVIDER,
    TASK_CREATED,
    CallFailed,
    CallResult,
    DataForSeoClient,
    classify,
)
from core.providers.dataforseo.locations import labs_language, location_code, serp_language
from core.providers.errors import BudgetExceeded, ProviderRequestInvalid, ProviderUnavailable
from core.usage.metering import Meter, UsageContext, to_usd

logger = logging.getLogger(__name__)

KEYWORD_IDEAS_PATH = "/v3/dataforseo_labs/google/keyword_ideas/live"
DOMAIN_RANK_OVERVIEW_PATH = "/v3/dataforseo_labs/google/domain_rank_overview/live"
RANKED_KEYWORDS_PATH = "/v3/dataforseo_labs/google/ranked_keywords/live"
ADS_SEARCH_VOLUME_PATH = "/v3/keywords_data/google_ads/search_volume/live"
SERP_TASK_POST_PATH = "/v3/serp/google/organic/task_post"
SERP_TASK_GET_PATH = "/v3/serp/google/organic/task_get/advanced/"
USER_DATA_PATH = "/v3/appendix/user_data"
# task_get codes meaning "not finished yet": Task Created, Task Handed, Task In Queue.
TASK_IN_PROGRESS = {20100, 40601, 40602}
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


_GOOGLE_HOST = re.compile(r"^(www\.)?google\.[a-z.]+$")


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

    async def serp_submit(
        self, tasks: list[SerpTask], country: str, language: str, depth: int
    ) -> SerpSubmitResult:
        """Queue up to 100 Google organic searches (standard queue, the cheapest).

        Paid when posted, so one reservation covers the POST and is settled with the
        cost DataForSEO reports for all its entries. Never retried: a POST that may
        have reached DataForSEO could create (and bill) the tasks twice.
        """
        if not tasks or len(tasks) > pricing.SERP_MAX_TASKS_PER_POST:
            raise ValueError(f"1 to {pricing.SERP_MAX_TASKS_PER_POST} tasks per post")
        try:
            location = location_code(country)
        except ValueError as exc:
            raise ProviderRequestInvalid(str(exc), provider=PROVIDER) from exc
        depth = max(10, min(100, depth))
        payload = [
            {
                "keyword": t.keyword,
                "location_code": location,
                "language_code": serp_language(language),
                "device": t.device,
                "os": "windows" if t.device == "desktop" else "android",
                "depth": depth,
                # DataForSEO swaps in Google's plain results when it was served a
                # fake ("poisoned") page that leaves out sites that really rank.
                "resolve_poisoned_results": True,
                "tag": t.tag,
            }
            for t in tasks
        ]
        estimate = pricing.estimate(
            "serp_submit", keywords=[t.keyword for t in tasks], depth=depth, resolve_poisoned=True
        )
        reservation = await self.meter.reserve(
            self.ctx, PROVIDER, SERP_TASK_POST_PATH, estimate, units={"tasks": len(tasks)}
        )
        try:
            result = await self.client.post(SERP_TASK_POST_PATH, payload, retry=False)
        except CallFailed as failed:
            units: dict[str, object] = {"attempts": [a.as_dict() for a in failed.attempts]}
            message = f"{type(failed.error).__name__}: {failed.error.detail or failed.error}"
            if failed.billable:
                await self.meter.settle_failed(reservation, message, failed.cost_usd, units)
            else:
                await self.meter.release(reservation, message, units)
            raise failed.error from failed
        except BaseException:
            await self.meter.settle_failed(reservation, "unexpected error during call")
            raise

        submitted: list[SubmittedTask] = []
        known = {t.tag for t in tasks}
        entries = [e for e in (result.body.get("tasks") or []) if isinstance(e, dict)]
        for entry in entries:
            tag = (entry.get("data") or {}).get("tag")
            if tag not in known:
                continue
            if entry.get("status_code") == TASK_CREATED and entry.get("id"):
                submitted.append(SubmittedTask(tag=tag, task_id=entry["id"]))
            else:
                submitted.append(
                    SubmittedTask(
                        tag=tag, error=f"{entry.get('status_code')}: {entry.get('status_message')}"
                    )
                )
        answered = {s.tag for s in submitted}
        submitted += [
            SubmittedTask(tag=t.tag, error="no answer for this task")
            for t in tasks
            if t.tag not in answered
        ]
        # Cost over every entry, accepted or not, so anything charged is counted.
        cost = result.cost_usd or sum((to_usd(e.get("cost") or 0) for e in entries), Decimal(0))
        await self.meter.settle(
            reservation,
            cost,
            {
                "tasks": len(tasks),
                "accepted": sum(1 for s in submitted if s.task_id),
                "depth": depth,
                "attempts": [a.as_dict() for a in result.attempts],
            },
        )
        return SerpSubmitResult(tasks=submitted, cost_usd=cost)

    async def serp_collect(self, task_id: str) -> SerpResult:
        """Read one queued search. Free (it was paid at task_post), so not metered."""
        try:
            result = await self.client.get(SERP_TASK_GET_PATH + task_id)
        except CallFailed as failed:
            raise failed.error from failed
        task = _first_task(result.body)
        status = task.get("status_code")
        if status in TASK_IN_PROGRESS:
            return SerpResult(status="pending")
        if _is_no_results(task):
            return SerpResult(status="done")  # a valid empty results page
        if status != OK:
            return SerpResult(status="failed", message=f"{status}: {task.get('status_message')}")
        result_block = (task.get("result") or [{}])[0] or {}
        items = [_serp_item(i) for i in (result_block.get("items") or []) if isinstance(i, dict)]
        return SerpResult(status="done", items=[i for i in items if i is not None])

    async def lighthouse(self, url: str, mobile: bool = False) -> LighthouseResult:
        """Lighthouse report for one page (OnPage Lighthouse live). Never retried: the
        call runs a real browser for tens of seconds and is billed even if we time out."""
        payload = {
            "url": url,
            "for_mobile": mobile,
            # The request names categories with underscores; the report keys them the
            # Lighthouse way, with hyphens (see _lighthouse_score).
            "categories": list(LIGHTHOUSE_CATEGORIES),
        }
        task, cost = await self._metered_post(
            "lighthouse", LIGHTHOUSE_PATH, payload, self.estimate("lighthouse"), retry=False
        )
        report = (task.get("result") or [{}])[0] or {}
        return LighthouseResult(
            url=url,
            cost_usd=cost,
            raw=report,
            **{c: _lighthouse_score(report, c) for c in LIGHTHOUSE_CATEGORIES},
        )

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


LIGHTHOUSE_PATH = "/v3/on_page/lighthouse/live/json"
LIGHTHOUSE_CATEGORIES = ("performance", "seo", "accessibility", "best_practices")


def _lighthouse_score(report: dict[str, Any], category: str) -> int | None:
    """Lighthouse scores are 0 to 1 under categories["best-practices"] and so on."""
    categories = report.get("categories") or {}
    entry = categories.get(category.replace("_", "-")) or {}
    score = entry.get("score")
    return round(float(score) * 100) if isinstance(score, int | float) else None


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


def _host(url: str) -> str | None:
    try:
        host = urlsplit(url).hostname
    except ValueError:
        return None
    return host.lower() if host else None


def _serp_item(item: dict[str, Any]) -> SerpItem | None:
    kind = item.get("type")
    if not isinstance(kind, str):
        return None
    url = item.get("url")
    domain = item.get("domain")
    # Google wraps some results in a google.*/goto redirect, which DataForSEO reports
    # with domain google.com. The real site is in the breadcrumb ("https://site.com › x").
    if (
        isinstance(url, str)
        and urlsplit(url).path == "/goto"
        and _GOOGLE_HOST.match(_host(url) or "")
    ):
        crumb = str(item.get("breadcrumb") or "").split("›")[0].strip()
        domain = _host(crumb) if crumb.lower().startswith(("http://", "https://")) else None
    return SerpItem(
        type=kind,
        rank_group=item.get("rank_group"),
        rank_absolute=item.get("rank_absolute"),
        domain=domain.lower() if isinstance(domain, str) else None,
        url=url if isinstance(url, str) else None,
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
