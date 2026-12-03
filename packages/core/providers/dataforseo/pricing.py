"""DataForSEO prices and cost estimates (USD). The ONLY place DataForSEO prices live.

Checked 2026-12-03 against our account's own price table (the free
GET /v3/appendix/user_data `price` object) and docs/06. Re-check before changing
anything that spends real money:

    uv run python scripts/smoke_dataforseo.py --prices

Every estimate is an UPPER bound for the call: the reservation holds it, and the
settle replaces it with the real `cost` DataForSEO returns. Overestimating only
refuses a call slightly early near the budget; underestimating lets spend pass it.
"""

import math
import re
from decimal import Decimal

D = Decimal

# --- DataForSEO Labs (keyword ideas, domain overview, competitors), live.
# Per request + per returned row. include_clickstream_data doubles the price.
LABS_TASK_USD = D("0.012")
LABS_ROW_USD = D("0.00012")

# --- Keywords Data, Google Ads search volume, live. Per request (up to 1,000 keywords).
GOOGLE_ADS_LIVE_TASK_USD = D("0.09")
GOOGLE_ADS_MAX_KEYWORDS = 1000

# --- SERP, Google organic. Billed per page of 10 results.
SERP_STANDARD_PAGE_USD = D("0.0006")  # task_post, normal priority (queued)
SERP_PRIORITY_PAGE_USD = D("0.0012")  # task_post, high priority
SERP_LIVE_PAGE_USD = D("0.002")  # live/regular and live/advanced
SERP_EXTRA_PAGE_USD = D("0.00045")  # each page after the first, standard queue (OpenSEO)
SERP_OPERATOR_MULTIPLIER = 5  # keywords with site:, inurl:, ... cost 5x
SERP_MAX_TASKS_PER_POST = 100

# --- Backlinks, live. Per request + per row.
BACKLINKS_TASK_USD = D("0.024")
BACKLINKS_ROW_USD = D("0.000036")

# --- OnPage Lighthouse, live. Per page.
LIGHTHOUSE_LIVE_USD = D("0.005")

# --- AI Optimization, LLM mentions. Per request + per row.
LLM_MENTIONS_TASK_USD = D("0.1")
LLM_MENTIONS_ROW_USD = D("0.001")

# Appendix (locations, languages, errors, user_data) is free.

_SERP_OPERATOR = re.compile(
    r"(allinanchor|allintext|allintitle|allinurl|cache|define|definition|filetype|id|"
    r"inanchor|info|intext|intitle|inurl|link|site):",
    re.IGNORECASE,
)


def labs_usd(rows: int, clickstream: bool = False) -> Decimal:
    cost = LABS_TASK_USD + rows * LABS_ROW_USD
    return cost * 2 if clickstream else cost


def serp_task_usd(
    keyword: str,
    depth: int = 100,
    priority: str = "standard",
    resolve_poisoned: bool = False,
) -> Decimal:
    """One Google organic SERP task. A partial page of 10 costs a full page.

    resolve_poisoned_results (rank checks use it) makes DataForSEO re-check the
    page against Google's plain results; it costs one more first page per task.
    """
    pages = max(1, math.ceil(depth / 10))
    if priority == "live":
        cost = SERP_LIVE_PAGE_USD * pages
    else:
        first = SERP_PRIORITY_PAGE_USD if priority == "high" else SERP_STANDARD_PAGE_USD
        cost = first + (pages - 1) * SERP_EXTRA_PAGE_USD
        if resolve_poisoned:
            cost += first
    multiplier = SERP_OPERATOR_MULTIPLIER if _SERP_OPERATOR.search(keyword) else 1
    return cost * multiplier


def backlinks_usd(rows: int) -> Decimal:
    return BACKLINKS_TASK_USD + rows * BACKLINKS_ROW_USD


def llm_mentions_usd(rows: int) -> Decimal:
    return LLM_MENTIONS_TASK_USD + rows * LLM_MENTIONS_ROW_USD


def estimate(
    operation: str,
    *,
    limit: int = 0,
    keywords: list[str] | tuple[str, ...] = (),
    depth: int = 100,
    priority: str = "standard",
    clickstream: bool = False,
    resolve_poisoned: bool = False,
) -> Decimal:
    """Upper-bound cost of one provider operation, by the names used in SeoDataProvider."""
    if operation == "keyword_ideas":
        return labs_usd(limit, clickstream)
    if operation == "domain_rank_overview":
        return labs_usd(1)  # one row: the domain's totals for the market
    if operation == "ranked_keywords":
        return labs_usd(limit)
    if operation == "domain_overview":
        # domain_rank_overview, then ranked_keywords for the top `limit` keywords
        # (that second request is not made when no keywords are asked for).
        return labs_usd(1) + (labs_usd(limit) if limit > 0 else D("0"))
    if operation == "keyword_metrics":
        requests = max(1, math.ceil(len(keywords) / GOOGLE_ADS_MAX_KEYWORDS))
        return GOOGLE_ADS_LIVE_TASK_USD * requests
    if operation == "serp_submit":
        return sum((serp_task_usd(k, depth, priority, resolve_poisoned) for k in keywords), D("0"))
    if operation == "backlinks_summary":
        return backlinks_usd(1)
    if operation == "backlinks_list":
        return backlinks_usd(limit)
    if operation == "lighthouse":
        return LIGHTHOUSE_LIVE_USD
    if operation == "llm_mentions":
        return llm_mentions_usd(limit)
    raise ValueError(f"no price for operation {operation!r}")
