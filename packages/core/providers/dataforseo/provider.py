"""DataForSEO implementation of SeoDataProvider (docs/06), metered through core.usage.

Each paid call: estimate (pricing.py) -> reserve (may raise BudgetExceeded, before
any HTTP request) -> call -> settle with DataForSEO's real `cost`.
"""

import logging
from decimal import Decimal
from typing import Any

from core.providers.base import (
    AccountStatus,
    KeywordIdea,
    KeywordIdeasResult,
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
from core.providers.dataforseo.locations import location_code
from core.providers.errors import ProviderRequestInvalid, ProviderUnavailable
from core.usage.metering import Meter, UsageContext, to_usd

logger = logging.getLogger(__name__)

KEYWORD_IDEAS_PATH = "/v3/dataforseo_labs/google/keyword_ideas/live"
USER_DATA_PATH = "/v3/appendix/user_data"
MAX_KEYWORD_IDEAS = 1000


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
        try:
            location = location_code(country)
        except ValueError as exc:
            raise ProviderRequestInvalid(str(exc), provider=PROVIDER) from exc

        task_payload = {
            "keywords": [seed],
            "location_code": location,
            "language_code": language.lower(),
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


def _keyword_idea(item: dict[str, Any]) -> KeywordIdea | None:
    keyword = item.get("keyword")
    if not keyword:
        return None
    info = item.get("keyword_info") or {}
    props = item.get("keyword_properties") or {}
    intent = (item.get("search_intent_info") or {}).get("main_intent")
    monthly = [
        MonthlySearch(year=m["year"], month=m["month"], search_volume=m.get("search_volume"))
        for m in (info.get("monthly_searches") or [])
        if isinstance(m, dict) and m.get("year") and m.get("month")
    ]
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
