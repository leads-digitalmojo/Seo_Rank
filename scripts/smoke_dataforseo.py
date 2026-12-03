"""Smoke test for the paid providers (docs/06 "Testing"). Spends a few cents.

Makes one cheap, REAL call through the normal metered path, so the cost lands in
usage_events and shows on the org's usage page:

    make smoke ORG=<org uuid>                       # Labs keyword ideas (about a cent)
    make smoke ORG=<org uuid> ARGS="--prices"       # also compare pricing.py with the account
    make smoke ORG=<org uuid> ARGS="--anthropic"    # also one tiny Haiku call
    make smoke ORG=<org uuid> ARGS="--prove-block"  # show an over-budget call is refused

Reads settings from the environment (`make smoke` loads the root .env).
"""

import argparse
import asyncio
import dataclasses
import json
import sys
import uuid
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx

from core.db.session import create_engine, make_sessionmaker
from core.providers.anthropic.client import AnthropicClient
from core.providers.base import SerpTask
from core.providers.dataforseo import pricing
from core.providers.dataforseo.client import DataForSeoClient
from core.providers.dataforseo.provider import DataForSeoProvider
from core.providers.errors import BudgetExceeded
from core.rank.checks import match_position, serp_features
from core.settings import get_settings
from core.usage.alerts import owner_email_alerts
from core.usage.metering import Meter, UsageContext

MIN_BALANCE_USD = Decimal("1")


class RecordingTransport(httpx.AsyncBaseTransport):
    """Passes requests through and keeps the last JSON body (to save as a test fixture)."""

    def __init__(self) -> None:
        self.inner = httpx.AsyncHTTPTransport()
        self.requests = 0
        self.last_body: dict[str, Any] | None = None

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        self.requests += 1
        response = await self.inner.handle_async_request(request)
        content = await response.aread()  # already decompressed
        try:
            self.last_body = json.loads(content)
        except ValueError:
            self.last_body = None
        # The body is no longer gzip, so drop the headers that describe the old encoding.
        headers = [
            (k, v)
            for k, v in response.headers.items()
            if k.lower() not in ("content-encoding", "content-length")
        ]
        return httpx.Response(
            response.status_code, headers=headers, content=content, request=request
        )


# (path in the account's price table, priority, cost_type, our constant)
PRICE_CHECKS = [
    (("dataforseo_labs", "keyword_ideas", "live"), "priority_normal", "per_request",
     pricing.LABS_TASK_USD),
    (("dataforseo_labs", "keyword_ideas", "live"), "priority_normal", "per_result",
     pricing.LABS_ROW_USD),
    (("dataforseo_labs", "domain_rank_overview", "live"), "priority_normal", "per_request",
     pricing.LABS_TASK_USD),
    (("dataforseo_labs", "domain_rank_overview", "live"), "priority_normal", "per_result",
     pricing.LABS_ROW_USD),
    (("dataforseo_labs", "ranked_keywords", "live"), "priority_normal", "per_request",
     pricing.LABS_TASK_USD),
    (("dataforseo_labs", "ranked_keywords", "live"), "priority_normal", "per_result",
     pricing.LABS_ROW_USD),
    (("serp", "task_post"), "priority_normal", "per_request", pricing.SERP_STANDARD_PAGE_USD),
    (("serp", "task_post"), "priority_high", "per_request", pricing.SERP_PRIORITY_PAGE_USD),
    (("serp", "live", "regular"), "priority_normal", "per_request", pricing.SERP_LIVE_PAGE_USD),
    (("keywords_data", "google_ads", "search_volume", "live"), "priority_normal", "per_request",
     pricing.GOOGLE_ADS_LIVE_TASK_USD),
    (("backlinks", "summary", "live"), "priority_normal", "per_request",
     pricing.BACKLINKS_TASK_USD),
    (("backlinks", "summary", "live"), "priority_normal", "per_result",
     pricing.BACKLINKS_ROW_USD),
    (("on_page", "lighthouse", "live"), "priority_normal", "per_request",
     pricing.LIGHTHOUSE_LIVE_USD),
    (("ai_optimization", "llm_mentions", "search", "live"), "priority_normal", "per_request",
     pricing.LLM_MENTIONS_TASK_USD),
    (("ai_optimization", "llm_mentions", "search", "live"), "priority_normal", "per_result",
     pricing.LLM_MENTIONS_ROW_USD),
]  # fmt: skip


def check_prices(price_table: dict[str, Any]) -> bool:
    ok = True
    for path, priority, cost_type, ours in PRICE_CHECKS:
        node: Any = price_table
        for key in path:
            node = node.get(key, {}) if isinstance(node, dict) else {}
        entries = node.get(priority, []) if isinstance(node, dict) else []
        theirs = next((e["cost"] for e in entries if e.get("cost_type") == cost_type), None)
        match = theirs is not None and Decimal(str(theirs)) == ours
        ok = ok and match
        label = "/".join(path) + f" {priority} {cost_type}"
        print(f"  {'ok ' if match else 'DIFF'} {label}: ours {ours}, account {theirs}")
    return ok


async def main(args: argparse.Namespace) -> int:
    settings = get_settings()
    engine = create_engine(settings)
    if engine is None:
        print("DATABASE_URL is not set", file=sys.stderr)
        return 2
    sessionmaker = make_sessionmaker(engine)
    meter = Meter(sessionmaker, settings, on_alert=owner_email_alerts(sessionmaker, settings))
    ctx = UsageContext(org_id=uuid.UUID(args.org_id), feature="smoke_test")
    recorder = RecordingTransport()
    provider = DataForSeoProvider(DataForSeoClient(settings, transport=recorder), meter, ctx)
    exit_code = 0
    try:
        account = await provider.account_status()
        print(f"DataForSEO account {account.login}: balance ${account.balance_usd} (free call)")
        if account.balance_usd is None or account.balance_usd < MIN_BALANCE_USD:
            print("Balance is below $1. Top up before running paid calls.", file=sys.stderr)
            return 1

        if args.prices:
            print("Prices in pricing.py vs the account's price table:")
            raw = await provider.client.get("/v3/appendix/user_data")
            table = raw.body["tasks"][0]["result"][0]["price"]
            if not check_prices(table):
                print("Prices differ: update pricing.py and docs/06 before spending.")
                exit_code = 1

        estimate = provider.estimate("keyword_ideas", limit=args.limit)
        market = f"{args.country}/{args.language}"
        print(f"Labs keyword ideas for {args.seed!r} ({market}), limit {args.limit}")
        print(f"  estimate ${estimate}")
        try:
            result = await provider.keyword_ideas(
                args.seed, args.country, args.language, args.limit
            )
        except BudgetExceeded as exc:
            print(f"  blocked by the {exc.scope} budget before any request was sent: {exc}")
            return 1
        print(f"  charged ${result.cost_usd}; {len(result.items)} ideas:")
        for idea in result.items:
            print(f"    {idea.keyword!r}: volume {idea.search_volume}, kd {idea.difficulty}")
        if args.record and recorder.last_body:
            await asyncio.to_thread(
                Path(args.record).write_text, json.dumps(recorder.last_body, indent=2) + "\n"
            )
            print(f"  raw response saved to {args.record}")

        if args.domain:
            estimate = provider.estimate("domain_overview", limit=args.limit)
            print(f"Domain overview for {args.domain!r} ({market}), top {args.limit} keywords")
            print(f"  estimate ${estimate} (two Labs requests)")
            overview = await provider.domain_overview(
                args.domain, args.country, args.language, args.limit
            )
            print(
                f"  charged ${overview.cost_usd}; organic traffic {overview.organic_traffic}, "
                f"keywords {overview.organic_keywords}, positions {overview.positions}"
            )
            for kw in overview.top_keywords:
                print(f"    {kw.keyword!r}: position {kw.position}, traffic {kw.traffic}")

        if args.ads:
            keywords = [i.keyword for i in result.items]
            ads_estimate = provider.estimate("keyword_metrics", keywords=keywords)
            print(f"Google Ads volume for {keywords} (estimate ${ads_estimate})")
            metrics = await provider.keyword_metrics(keywords, args.country, args.language)
            print(f"  charged ${metrics.cost_usd}; skipped {metrics.skipped}")
            for m in metrics.items:
                print(f"    {m.keyword!r}: volume {m.search_volume}, cpc {m.cpc}")

        if args.serp:
            exit_code = max(exit_code, await check_serp(provider, recorder, args))

        if args.lighthouse:
            print(f"Lighthouse for {args.lighthouse} (estimate ${provider.estimate('lighthouse')})")
            report = await provider.lighthouse(args.lighthouse)
            print(
                f"  charged ${report.cost_usd}; performance {report.performance}, "
                f"seo {report.seo}, accessibility {report.accessibility}, "
                f"best practices {report.best_practices}"
            )
            if report.performance is None and report.seo is None:
                print("  no scores parsed: check the response shape", file=sys.stderr)
                exit_code = 1

        if args.anthropic:
            claude = AnthropicClient(meter, ctx, settings)
            message = await claude.create(
                model=settings.anthropic_model_bulk,
                max_tokens=20,
                messages=[{"role": "user", "content": "Reply with the single word OK."}],
            )
            text = next((b.text for b in message.content if b.type == "text"), "")
            tokens = f"{message.usage.input_tokens} in, {message.usage.output_tokens} out"
            print(f"Anthropic {settings.anthropic_model_bulk}: {text.strip()!r} ({tokens})")

        if args.prove_block:
            # A platform cap of $0 must refuse the call before any request is sent.
            zero_cap = settings.model_copy(update={"global_monthly_cap_usd": 0.0})
            capped = dataclasses.replace(meter, settings=zero_cap)
            blocked = DataForSeoProvider(
                DataForSeoClient(settings, transport=recorder), capped, ctx
            )
            before = recorder.requests
            try:
                await blocked.keyword_ideas(args.seed, args.country, args.language, args.limit)
                print("FAIL: the over-budget call was not blocked", file=sys.stderr)
                exit_code = 1
            except BudgetExceeded as exc:
                sent = recorder.requests - before
                print(f"Blocked as expected ({exc.scope} budget); requests sent: {sent}")
                if sent:
                    exit_code = 1

        print(f"Usage page: {settings.app_base_url}/app/{args.org_id}/usage")
        return exit_code
    finally:
        await engine.dispose()


async def check_serp(
    provider: DataForSeoProvider, recorder: RecordingTransport, args: argparse.Namespace
) -> int:
    """One live rank check (top 10, standard queue): post the task, wait, read it back."""
    estimate = provider.estimate(
        "serp_submit", keywords=[args.seed], depth=10, resolve_poisoned=True
    )
    print(f"Rank check: where does {args.serp!r} rank for {args.seed!r}? (estimate ${estimate})")
    submitted = await provider.serp_submit(
        [SerpTask(tag="smoke", keyword=args.seed, device="desktop")],
        args.country,
        args.language,
        depth=10,
    )
    task = submitted.tasks[0]
    print(f"  charged ${submitted.cost_usd}; task {task.task_id} {task.error or ''}")
    if task.task_id is None:
        return 1
    for _ in range(40):  # the standard queue usually answers within a few minutes
        await asyncio.sleep(15)
        result = await provider.serp_collect(task.task_id)
        if result.status == "pending":
            print("  still in the queue…")
            continue
        if result.status == "failed":
            print(f"  failed: {result.message}", file=sys.stderr)
            return 1
        if args.record_serp and recorder.last_body:
            await asyncio.to_thread(
                Path(args.record_serp).write_text, json.dumps(recorder.last_body, indent=2) + "\n"
            )
            print(f"  raw response saved to {args.record_serp}")
        for item in result.items:
            if item.type == "organic":
                print(f"    {item.rank_group:>3} {item.domain} {item.url}")
        position, url = match_position(result.items, args.serp)
        print(f"  {args.serp}: position {position} {url or ''}")
        print(f"  SERP features: {serp_features(result.items)}")
        return 0
    print("  no result after 10 minutes; the worker would keep waiting", file=sys.stderr)
    return 1


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--org-id", required=True, help="org that pays for the smoke calls")
    parser.add_argument("--seed", default="seo tools")
    parser.add_argument("--country", default="IN")
    parser.add_argument("--language", default="en")
    parser.add_argument("--limit", type=int, default=3)
    parser.add_argument("--prices", action="store_true", help="compare pricing.py (free)")
    parser.add_argument("--anthropic", action="store_true", help="one tiny Haiku call")
    parser.add_argument("--domain", help="also run a domain overview (top --limit keywords)")
    parser.add_argument(
        "--ads", action="store_true", help="also fetch Google Ads volume for the ideas"
    )
    parser.add_argument("--serp", help="also check where this domain ranks for --seed (top 10)")
    parser.add_argument("--prove-block", action="store_true", help="show a refused call")
    parser.add_argument("--lighthouse", help="also score this page with Lighthouse (about $0.005)")
    parser.add_argument("--record-serp", help="save the raw SERP response here")
    parser.add_argument("--record", help="save the raw Labs response here (test fixture)")
    sys.exit(asyncio.run(main(parser.parse_args())))
