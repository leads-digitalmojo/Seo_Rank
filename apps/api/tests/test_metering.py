"""Estimate, reserve, call, settle (docs/08) against the local test database."""

import asyncio
from datetime import timedelta
from decimal import Decimal

import pytest

from core.providers.errors import BudgetExceeded
from core.usage.metering import (
    STALE_ERROR,
    Meter,
    month_start,
    sweep_stale_reservations,
)

from .conftest import make_test_settings

D = Decimal


def month_row(env) -> tuple[Decimal, Decimal, Decimal]:
    rows = env.query(
        "SELECT budget_usd, spent_usd, reserved_usd FROM org_budget_months "
        "WHERE org_id = %s AND month = %s",
        env.org_id,
        month_start(),
    )
    return rows[0] if rows else (None, D(0), D(0))


def event(env, event_id) -> dict:
    cols = ["status", "estimated_usd", "actual_usd", "error", "units", "settled_at"]
    row = env.query(f"SELECT {', '.join(cols)} FROM usage_events WHERE id = %s", event_id)[0]
    return dict(zip(cols, row, strict=True))


async def test_reserve_then_settle_moves_estimate_to_actual(usage_env) -> None:
    meter = usage_env.meter()
    res = await meter.reserve(usage_env.ctx(), "dataforseo", "/x", D("0.05"))
    assert month_row(usage_env) == (D("100.00"), D(0), D("0.05"))
    assert event(usage_env, res.event_id)["status"] == "reserved"

    await meter.settle(res, D("0.0132"), units={"result_count": 10}, request_id="task-1")
    assert month_row(usage_env) == (D("100.00"), D("0.0132"), D(0))
    ev = event(usage_env, res.event_id)
    assert ev["status"] == "settled"
    assert ev["actual_usd"] == D("0.0132")
    assert ev["units"]["result_count"] == 10
    assert ev["settled_at"] is not None


async def test_tiny_costs_are_not_rounded_away(usage_env) -> None:
    meter = usage_env.meter()
    res = await meter.reserve(usage_env.ctx(), "anthropic", "/v1/messages", D("0.00001"))
    await meter.settle(res, D("0.00000375"))
    assert month_row(usage_env)[1] == D("0.00000375")


async def test_zero_budget_blocks_before_anything_is_recorded(usage_env) -> None:
    usage_env.set_budget("0")
    with pytest.raises(BudgetExceeded) as exc:
        await usage_env.meter().reserve(usage_env.ctx(), "dataforseo", "/x", D("0.01"))
    assert exc.value.scope == "org"
    assert usage_env.query("SELECT count(*) FROM usage_events")[0][0] == 0


async def test_budget_counts_spent_and_reserved(usage_env) -> None:
    usage_env.set_budget("1")
    meter = usage_env.meter()
    first = await meter.reserve(usage_env.ctx(), "dataforseo", "/x", D("0.60"))
    with pytest.raises(BudgetExceeded):  # 0.60 held + 0.50 > 1.00
        await meter.reserve(usage_env.ctx(), "dataforseo", "/x", D("0.50"))
    await meter.settle(first, D("0.30"))
    await meter.reserve(usage_env.ctx(), "dataforseo", "/x", D("0.50"))  # 0.30 + 0.50 fits


async def test_global_cap_blocks_all_orgs(usage_env) -> None:
    settings = make_test_settings(usage_env.db, global_monthly_cap_usd=0.10)
    meter = Meter(usage_env.sessionmaker, settings)
    await meter.reserve(usage_env.ctx(), "dataforseo", "/x", D("0.08"))
    with pytest.raises(BudgetExceeded) as exc:
        await meter.reserve(usage_env.ctx(), "dataforseo", "/x", D("0.05"))
    assert exc.value.scope == "global"


async def test_concurrent_reservations_cannot_both_pass_the_budget(usage_env) -> None:
    usage_env.set_budget("1")
    meter = usage_env.meter()
    results = await asyncio.gather(
        *[meter.reserve(usage_env.ctx(), "dataforseo", "/x", D("0.60")) for _ in range(5)],
        return_exceptions=True,
    )
    passed = [r for r in results if not isinstance(r, BaseException)]
    blocked = [r for r in results if isinstance(r, BudgetExceeded)]
    assert len(passed) == 1
    assert len(blocked) == 4
    assert month_row(usage_env)[2] == D("0.60")


async def test_release_charges_nothing(usage_env) -> None:
    meter = usage_env.meter()
    res = await meter.reserve(usage_env.ctx(), "dataforseo", "/x", D("0.05"))
    await meter.release(res, "balance too low")
    assert month_row(usage_env)[1:] == (D(0), D(0))
    ev = event(usage_env, res.event_id)
    assert (ev["status"], ev["actual_usd"], ev["error"]) == ("failed", D(0), "balance too low")


async def test_failed_billable_counts_the_estimate_when_cost_unknown(usage_env) -> None:
    meter = usage_env.meter()
    res = await meter.reserve(usage_env.ctx(), "dataforseo", "/x", D("0.05"))
    await meter.settle_failed(res, "timeout")
    assert month_row(usage_env)[1:] == (D("0.05"), D(0))
    assert event(usage_env, res.event_id)["status"] == "failed_billable"


async def test_failed_billable_uses_the_reported_cost(usage_env) -> None:
    meter = usage_env.meter()
    res = await meter.reserve(usage_env.ctx(), "dataforseo", "/x", D("0.05"))
    await meter.settle_failed(res, "task failed", D("0.012"))
    assert month_row(usage_env)[1] == D("0.012")


async def test_finishing_twice_is_ignored(usage_env) -> None:
    meter = usage_env.meter()
    res = await meter.reserve(usage_env.ctx(), "dataforseo", "/x", D("0.05"))
    await meter.settle(res, D("0.01"))
    await meter.settle(res, D("0.01"))
    await meter.release(res, "late")
    assert month_row(usage_env)[1:] == (D("0.01"), D(0))


async def test_80_percent_warning_is_sent_once(usage_env) -> None:
    usage_env.set_budget("1")
    meter = usage_env.meter()
    for cost in ("0.50", "0.31", "0.05"):
        res = await meter.reserve(usage_env.ctx(), "dataforseo", "/x", D(cost))
        await meter.settle(res, D(cost))
    kinds = [a.kind for a in usage_env.alerts]
    assert kinds.count("budget_80") == 1
    assert kinds.count("daily_25") == 1  # 0.50 in one day is over 25% of $1


async def test_no_alerts_for_small_spend(usage_env) -> None:
    meter = usage_env.meter()
    res = await meter.reserve(usage_env.ctx(), "dataforseo", "/x", D("0.05"))
    await meter.settle(res, D("0.05"))
    assert usage_env.alerts == []


async def test_failing_alert_handler_does_not_break_settle(usage_env) -> None:
    usage_env.set_budget("0.10")

    async def broken(alert) -> None:
        raise RuntimeError("email down")

    meter = Meter(usage_env.sessionmaker, usage_env.settings, on_alert=broken)
    res = await meter.reserve(usage_env.ctx(), "dataforseo", "/x", D("0.09"))
    await meter.settle(res, D("0.09"))
    assert event(usage_env, res.event_id)["status"] == "settled"


async def test_sweeper_settles_stale_reservations_at_the_estimate(usage_env) -> None:
    meter = usage_env.meter()
    stale = await meter.reserve(usage_env.ctx(), "dataforseo", "/x", D("0.05"))
    fresh = await meter.reserve(usage_env.ctx(), "dataforseo", "/x", D("0.02"))
    usage_env.query(
        "UPDATE usage_events SET created_at = now() - interval '2 hours' WHERE id = %s "
        "RETURNING id",
        stale.event_id,
    )
    swept = await sweep_stale_reservations(
        usage_env.sessionmaker, timedelta(hours=1), usage_env.settings
    )
    assert swept == 1
    ev = event(usage_env, stale.event_id)
    assert (ev["status"], ev["actual_usd"], ev["error"]) == (
        "failed_billable",
        D("0.05"),
        STALE_ERROR,
    )
    assert event(usage_env, fresh.event_id)["status"] == "reserved"
    assert month_row(usage_env)[1:] == (D("0.05"), D("0.02"))


async def test_budget_row_follows_org_budget_changes(usage_env) -> None:
    meter = usage_env.meter()
    await meter.reserve(usage_env.ctx(), "dataforseo", "/x", D("0.01"))
    usage_env.set_budget("250")
    await meter.reserve(usage_env.ctx(), "dataforseo", "/x", D("0.01"))
    assert month_row(usage_env)[0] == D("250.00")
