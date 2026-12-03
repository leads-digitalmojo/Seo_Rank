"""Usage ledger reads: event list, monthly summary, CSV export (docs/05, docs/08).

Any member of the org may view usage (docs/09: "view projects and data").
"""

import csv
import io
import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import Date, Select, cast, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import SQLCoreOperations

from app.access import require_member
from app.auth import CurrentUser
from app.errors import ApiError
from app.pagination import encode_cursor, paginate
from app.schemas import Page, UsageBucket, UsageEventOut, UsageSummary
from core.db.models import Organization, OrgBudgetMonth, Profile, UsageEvent, UsageStatus
from core.usage.metering import WARN_AT_FRACTION, month_start

ZERO = Decimal("0")
CHARGED = (UsageStatus.settled, UsageStatus.failed_billable)
EXPORT_MAX_ROWS = 50_000
ONE_DAY = timedelta(days=1)


def parse_month(value: str | None) -> date:
    """'2026-12' -> date(2026, 12, 1). None means the current month."""
    if value is None:
        return month_start()
    try:
        year, month = value.split("-")
        return date(int(year), int(month), 1)
    except ValueError as exc:
        raise ApiError(422, "validation_error", "month must look like 2026-12") from exc


def next_month(month: date) -> date:
    return date(month.year + (month.month == 12), month.month % 12 + 1, 1)


def as_utc(day: date) -> datetime:
    return datetime(day.year, day.month, day.day, tzinfo=UTC)


async def month_totals(
    session: AsyncSession, org_id: uuid.UUID, month: date | None = None
) -> tuple[Decimal, Decimal]:
    """(spent, reserved) for the org this month, from the budget row."""
    row = await session.get(OrgBudgetMonth, (org_id, month or month_start()))
    if row is None:
        return ZERO, ZERO
    return row.spent_usd, row.reserved_usd


def is_warning(budget: Decimal, spent: Decimal, reserved: Decimal) -> bool:
    return budget > ZERO and spent + reserved >= budget * WARN_AT_FRACTION


async def list_events(
    session: AsyncSession,
    user: CurrentUser,
    org_id: uuid.UUID,
    limit: int,
    cursor: str | None,
    date_from: date | None = None,
    date_to: date | None = None,
    provider: str | None = None,
    feature: str | None = None,
) -> Page[UsageEventOut]:
    await require_member(session, org_id, user)
    stmt = _filtered(org_id, date_from, date_to, provider, feature)
    stmt = paginate(stmt, UsageEvent.created_at, UsageEvent.id, limit, cursor)
    rows = (await session.execute(stmt)).all()
    items = [_event_out(event, email) for event, email in rows[:limit]]
    next_cursor = None
    if len(rows) > limit:
        last = rows[limit - 1][0]
        next_cursor = encode_cursor(last.created_at, last.id)
    return Page[UsageEventOut](items=items, next_cursor=next_cursor)


async def export_csv(
    session: AsyncSession,
    user: CurrentUser,
    org_id: uuid.UUID,
    date_from: date | None = None,
    date_to: date | None = None,
    provider: str | None = None,
    feature: str | None = None,
) -> str:
    await require_member(session, org_id, user)
    stmt = (
        _filtered(org_id, date_from, date_to, provider, feature)
        .order_by(UsageEvent.created_at.desc(), UsageEvent.id.desc())
        .limit(EXPORT_MAX_ROWS)
    )
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(
        [
            "created_at",
            "user",
            "feature",
            "provider",
            "endpoint",
            "status",
            "estimated_usd",
            "actual_usd",
            "project_id",
            "error",
        ]
    )
    for event, email in (await session.execute(stmt)).all():
        writer.writerow(
            [
                event.created_at.isoformat(),
                _csv_safe(email or ""),
                _csv_safe(event.feature),
                event.provider,
                _csv_safe(event.endpoint),
                event.status,
                event.estimated_usd,
                "" if event.actual_usd is None else event.actual_usd,
                event.project_id or "",
                _csv_safe(event.error or ""),
            ]
        )
    return out.getvalue()


async def summary(
    session: AsyncSession, user: CurrentUser, org_id: uuid.UUID, month: date
) -> UsageSummary:
    await require_member(session, org_id, user)
    org = await session.get(Organization, org_id)
    assert org is not None
    row = await session.get(OrgBudgetMonth, (org_id, month))
    budget = row.budget_usd if row and month != month_start() else org.monthly_budget_usd
    spent = row.spent_usd if row else ZERO
    reserved = row.reserved_usd if row else ZERO

    charged = (
        UsageEvent.org_id == org_id,
        UsageEvent.created_at >= as_utc(month),
        UsageEvent.created_at < as_utc(next_month(month)),
        UsageEvent.status.in_(CHARGED),
    )

    async def buckets(key: SQLCoreOperations[Any]) -> list[UsageBucket]:
        stmt = (
            select(key, func.coalesce(func.sum(UsageEvent.actual_usd), 0), func.count())
            .where(*charged)
            .group_by(key)
        )
        rows = (await session.execute(stmt)).all()
        return [UsageBucket(key=str(k or ""), usd=Decimal(usd), calls=n) for k, usd, n in rows]

    day = cast(func.timezone("UTC", UsageEvent.created_at), Date)
    by_day = sorted(await buckets(day), key=lambda b: b.key)
    return UsageSummary(
        month=month,
        budget_usd=budget,
        spent_usd=spent,
        reserved_usd=reserved,
        budget_warning=is_warning(budget, spent, reserved) if month == month_start() else False,
        by_feature=_largest_first(await buckets(UsageEvent.feature)),
        by_provider=_largest_first(await buckets(UsageEvent.provider)),
        by_project=_largest_first(await buckets(UsageEvent.project_id)),
        by_day=by_day,
    )


def _filtered(
    org_id: uuid.UUID,
    date_from: date | None,
    date_to: date | None,
    provider: str | None,
    feature: str | None,
) -> Select[UsageEvent, str]:
    stmt = (
        select(UsageEvent, Profile.email)
        .outerjoin(Profile, Profile.id == UsageEvent.user_id)
        .where(UsageEvent.org_id == org_id)
    )
    if date_from is not None:
        stmt = stmt.where(UsageEvent.created_at >= as_utc(date_from))
    if date_to is not None:  # inclusive: the whole of date_to
        stmt = stmt.where(UsageEvent.created_at < as_utc(date_to) + ONE_DAY)
    if provider:
        stmt = stmt.where(UsageEvent.provider == provider)
    if feature:
        stmt = stmt.where(UsageEvent.feature == feature)
    return stmt


def _largest_first(items: list[UsageBucket]) -> list[UsageBucket]:
    return sorted(items, key=lambda b: b.usd, reverse=True)


def _event_out(event: UsageEvent, email: str | None) -> UsageEventOut:
    out = UsageEventOut.model_validate(event)
    out.user_email = email
    return out


def _csv_safe(value: str) -> str:
    """Stop spreadsheet apps from running a cell as a formula (CSV injection)."""
    if value and value[0] in "=+-@\t\r":
        return "'" + value
    return value
