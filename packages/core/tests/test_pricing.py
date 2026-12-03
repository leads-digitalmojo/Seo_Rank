from decimal import Decimal

import pytest

from core.providers.dataforseo import pricing

D = Decimal


def test_labs_price_per_request_and_row() -> None:
    assert pricing.estimate("keyword_ideas", limit=100) == D("0.024")
    assert pricing.estimate("keyword_ideas", limit=100, clickstream=True) == D("0.048")
    assert pricing.estimate("domain_rank_overview") == D("0.01212")
    assert pricing.estimate("ranked_keywords", limit=100) == D("0.024")
    # overview row + 100 top keywords: two Labs requests
    assert pricing.estimate("domain_overview", limit=100) == D("0.03612")
    assert pricing.estimate("domain_overview", limit=0) == D("0.01212")  # totals only


def test_rank_check_pricing() -> None:
    # Standard queue, top 30, with resolve_poisoned_results: 2 first pages + 2 extra pages.
    assert pricing.serp_task_usd("shoes", depth=30, resolve_poisoned=True) == D("0.0021")
    assert pricing.estimate(
        "serp_submit", keywords=["a", "b"], depth=30, resolve_poisoned=True
    ) == D("0.0042")


def test_serp_pricing() -> None:
    assert pricing.serp_task_usd("seo tools", depth=10) == D("0.0006")
    assert pricing.serp_task_usd("seo tools", depth=20) == D("0.00105")
    assert pricing.serp_task_usd("seo tools", depth=15) == D("0.00105")  # partial page = full
    assert pricing.serp_task_usd("site:example.com", depth=10) == D("0.0030")  # 5x operator
    assert pricing.serp_task_usd("seo", depth=10, priority="high") == D("0.0012")
    assert pricing.estimate("serp_submit", keywords=["a", "b"], depth=10) == D("0.0012")


def test_other_prices() -> None:
    assert pricing.estimate("keyword_metrics", keywords=["a"] * 1001) == D("0.18")
    assert pricing.estimate("backlinks_list", limit=1000) == D("0.060")
    assert pricing.estimate("lighthouse") == D("0.005")
    assert pricing.estimate("llm_mentions", limit=10) == D("0.11")


def test_unknown_operation_has_no_price() -> None:
    with pytest.raises(ValueError):
        pricing.estimate("nope")
