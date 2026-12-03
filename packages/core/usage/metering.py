"""Estimate, reserve, call, settle (docs/08).

Every paid provider call goes through a `Meter`:

    reservation = await meter.reserve(ctx, "dataforseo", endpoint, estimate)  # may raise
    ... make the call ...
    await meter.settle(reservation, actual_usd)          # call worked
    await meter.release(reservation, error)              # call failed, provider did not charge
    await meter.settle_failed(reservation, error, cost)  # call failed, may have been charged

Each step runs in its own short transaction on its own session and commits before
returning, so a reservation is visible to concurrent requests before the paid call
starts, and a settle survives even if the caller's own transaction rolls back.

Fail closed: if the database cannot be reached, `reserve` raises and the call is
never made.
"""

import logging
import uuid
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from sqlalchemy import func, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from core.db.models import Organization, OrgBudgetMonth, UsageEvent, UsageStatus
from core.providers.errors import BudgetExceeded
from core.settings import Settings, get_settings

logger = logging.getLogger(__name__)

# Serializes every reservation so the global cap cannot be passed by two calls racing.
# A transaction-level lock, so it works through Supabase's transaction pooler.
GLOBAL_BUDGET_LOCK_KEY = 7_320_001

WARN_AT_FRACTION = Decimal("0.80")  # warn owners at 80% of the monthly budget
DAILY_ALERT_FRACTION = Decimal("0.25")  # alert if one day spends 25% of the monthly budget
ZERO = Decimal("0")


def to_usd(value: float | int | str | Decimal) -> Decimal:
    """Convert a provider's number to Decimal without float noise (0.1 -> Decimal('0.1'))."""
    if isinstance(value, Decimal):
        return value
    return Decimal(str(value))


def month_start(now: datetime | None = None) -> date:
    now = now or datetime.now(UTC)
    return date(now.year, now.month, 1)


@dataclass(frozen=True)
class UsageContext:
    """Who a paid call is for. org_id must come from a verified membership."""

    org_id: uuid.UUID
    feature: str  # e.g. "keyword_research", "rank_tracking", "site_audit", "smoke_test"
    user_id: uuid.UUID | None = None
    project_id: uuid.UUID | None = None


@dataclass(frozen=True)
class Reservation:
    event_id: uuid.UUID
    org_id: uuid.UUID
    month: date
    estimate_usd: Decimal


@dataclass(frozen=True)
class BudgetAlert:
    kind: str  # "budget_80" or "daily_25"
    org_id: uuid.UUID
    budget_usd: Decimal
    spent_usd: Decimal  # this month (budget_80) or today (daily_25)


AlertHandler = Callable[[BudgetAlert], Awaitable[None]]


@dataclass
class Meter:
    sessionmaker: async_sessionmaker[AsyncSession]
    settings: Settings = field(default_factory=get_settings)
    # Called after commit for each alert. Failures are logged, never raised.
    on_alert: AlertHandler | None = None

    # ------------------------------------------------------------------ check

    async def _month_totals(self, ctx: UsageContext) -> tuple[Decimal, Decimal, Decimal, Decimal]:
        """(org budget, org spent, org reserved, global used) for this month. No locks."""
        month = month_start()
        async with self.sessionmaker() as session:
            org_budget = await session.scalar(
                select(Organization.monthly_budget_usd).where(Organization.id == ctx.org_id)
            )
            if org_budget is None:
                raise LookupError(f"organization {ctx.org_id} not found")
            row = await session.scalar(
                select(OrgBudgetMonth).where(
                    OrgBudgetMonth.org_id == ctx.org_id, OrgBudgetMonth.month == month
                )
            )
            global_used = await session.scalar(
                select(
                    func.coalesce(
                        func.sum(OrgBudgetMonth.spent_usd + OrgBudgetMonth.reserved_usd), 0
                    )
                ).where(OrgBudgetMonth.month == month)
            )
        spent = row.spent_usd if row else ZERO
        reserved = row.reserved_usd if row else ZERO
        return to_usd(org_budget), spent, reserved, to_usd(global_used or 0)

    async def remaining(self, ctx: UsageContext) -> Decimal:
        """What the org can still spend this month: the smaller of its own headroom
        and the global cap's headroom. Read-only."""
        budget, spent, reserved, global_used = await self._month_totals(ctx)
        global_left = to_usd(self.settings.global_monthly_cap_usd) - global_used
        return max(ZERO, min(budget - spent - reserved, global_left))

    async def check(self, ctx: UsageContext, estimate_usd: Decimal) -> None:
        """Raise BudgetExceeded now if `estimate_usd` does not fit. Reserves nothing.

        For operations made of several paid calls: check the total before the first
        call, so the usual over-budget case is refused before anything is spent. Each
        call still reserves for itself, and that reservation is the binding check.
        """
        budget, spent, reserved, global_used = await self._month_totals(ctx)
        if spent + reserved + estimate_usd > budget:
            raise BudgetExceeded("org", budget, spent, reserved, estimate_usd)
        cap = to_usd(self.settings.global_monthly_cap_usd)
        if global_used + estimate_usd > cap:
            raise BudgetExceeded("global", cap, global_used, ZERO, estimate_usd)

    # ------------------------------------------------------------------ reserve

    async def reserve(
        self,
        ctx: UsageContext,
        provider: str,
        endpoint: str,
        estimate_usd: Decimal,
        units: Mapping[str, object] | None = None,
    ) -> Reservation:
        """Hold `estimate_usd` against this month's budget, or raise BudgetExceeded."""
        if estimate_usd < ZERO:
            raise ValueError("estimate must not be negative")
        month = month_start()
        async with self.sessionmaker() as session, session.begin():
            await session.execute(
                text("SELECT pg_advisory_xact_lock(:key)"), {"key": GLOBAL_BUDGET_LOCK_KEY}
            )
            org_budget = await session.scalar(
                select(Organization.monthly_budget_usd).where(Organization.id == ctx.org_id)
            )
            if org_budget is None:
                raise LookupError(f"organization {ctx.org_id} not found")

            await session.execute(
                insert(OrgBudgetMonth)
                .values(org_id=ctx.org_id, month=month, budget_usd=org_budget)
                .on_conflict_do_nothing()
            )
            row = await session.scalar(
                select(OrgBudgetMonth)
                .where(OrgBudgetMonth.org_id == ctx.org_id, OrgBudgetMonth.month == month)
                .with_for_update()
            )
            assert row is not None
            row.budget_usd = org_budget  # the owner may have changed it since

            if row.spent_usd + row.reserved_usd + estimate_usd > row.budget_usd:
                raise BudgetExceeded(
                    "org", row.budget_usd, row.spent_usd, row.reserved_usd, estimate_usd
                )

            global_cap = to_usd(self.settings.global_monthly_cap_usd)
            global_used = await session.scalar(
                select(
                    func.coalesce(
                        func.sum(OrgBudgetMonth.spent_usd + OrgBudgetMonth.reserved_usd), 0
                    )
                ).where(OrgBudgetMonth.month == month)
            )
            global_used = to_usd(global_used or 0)
            if global_used + estimate_usd > global_cap:
                raise BudgetExceeded("global", global_cap, global_used, ZERO, estimate_usd)

            row.reserved_usd += estimate_usd
            event = UsageEvent(
                id=uuid.uuid4(),
                org_id=ctx.org_id,
                project_id=ctx.project_id,
                user_id=ctx.user_id,
                provider=provider,
                endpoint=endpoint,
                feature=ctx.feature,
                units=dict(units or {}),
                estimated_usd=estimate_usd,
                status=UsageStatus.reserved,
            )
            session.add(event)
        return Reservation(event.id, ctx.org_id, month, estimate_usd)

    # ------------------------------------------------------------------ finish

    async def settle(
        self,
        reservation: Reservation,
        actual_usd: Decimal,
        units: Mapping[str, object] | None = None,
        request_id: str | None = None,
    ) -> None:
        """The call worked and cost `actual_usd` (the provider's real figure)."""
        await self._finish(reservation, UsageStatus.settled, actual_usd, units, request_id, None)

    async def release(
        self, reservation: Reservation, error: str, units: Mapping[str, object] | None = None
    ) -> None:
        """The call failed and the provider did not charge for it."""
        await self._finish(reservation, UsageStatus.failed, ZERO, units, None, error)

    async def settle_failed(
        self,
        reservation: Reservation,
        error: str,
        actual_usd: Decimal | None = None,
        units: Mapping[str, object] | None = None,
        request_id: str | None = None,
    ) -> None:
        """The call failed but may have been charged.

        Counts `actual_usd` if the provider reported a cost, otherwise the estimate
        (docs/08: fail toward counting the cost).
        """
        charge = reservation.estimate_usd if actual_usd is None else actual_usd
        await self._finish(
            reservation, UsageStatus.failed_billable, charge, units, request_id, error
        )

    async def _finish(
        self,
        reservation: Reservation,
        status: UsageStatus,
        charge: Decimal,
        units: Mapping[str, object] | None,
        request_id: str | None,
        error: str | None,
    ) -> None:
        now = datetime.now(UTC)
        alerts: list[BudgetAlert] = []
        async with self.sessionmaker() as session, session.begin():
            event = await session.get(UsageEvent, reservation.event_id, with_for_update=True)
            if event is None or event.status != UsageStatus.reserved:
                # Already finished (for example by the stale-reservation sweeper).
                logger.warning(
                    "usage event %s already finished; ignoring %s", reservation.event_id, status
                )
                return
            row = await session.scalar(
                select(OrgBudgetMonth)
                .where(
                    OrgBudgetMonth.org_id == reservation.org_id,
                    OrgBudgetMonth.month == reservation.month,
                )
                .with_for_update()
            )
            assert row is not None
            row.reserved_usd = max(ZERO, row.reserved_usd - reservation.estimate_usd)
            row.spent_usd += charge

            event.status = status
            event.actual_usd = charge
            event.settled_at = now
            event.error = error[:2000] if error else None
            if request_id:
                event.request_id = request_id
            if units:
                event.units = {**event.units, **units}

            if charge > ZERO:
                alerts = await self._check_alerts(session, row, reservation.org_id, now)

        for alert in alerts:
            await self._send_alert(alert)

    async def _check_alerts(
        self, session: AsyncSession, row: OrgBudgetMonth, org_id: uuid.UUID, now: datetime
    ) -> list[BudgetAlert]:
        alerts: list[BudgetAlert] = []
        budget = row.budget_usd
        if budget <= ZERO:
            return alerts
        if row.warned_80_at is None and row.spent_usd >= budget * WARN_AT_FRACTION:
            row.warned_80_at = now
            alerts.append(BudgetAlert("budget_80", org_id, budget, row.spent_usd))

        today = now.date()
        if row.daily_alert_on != today:
            day_start = datetime(today.year, today.month, today.day, tzinfo=UTC)
            # Includes the event being finished in this transaction (flushed by autoflush).
            spent_today = await session.scalar(
                select(func.coalesce(func.sum(UsageEvent.actual_usd), 0)).where(
                    UsageEvent.org_id == org_id,
                    UsageEvent.settled_at >= day_start,
                )
            )
            spent_today = to_usd(spent_today or 0)
            if spent_today >= budget * DAILY_ALERT_FRACTION:
                row.daily_alert_on = today
                alerts.append(BudgetAlert("daily_25", org_id, budget, spent_today))
        return alerts

    async def _send_alert(self, alert: BudgetAlert) -> None:
        logger.warning(
            "budget alert %s for org %s: spent $%s of $%s",
            alert.kind,
            alert.org_id,
            alert.spent_usd,
            alert.budget_usd,
        )
        if self.on_alert is None:
            return
        try:
            await self.on_alert(alert)
        except Exception:
            logger.exception("sending budget alert %s failed", alert.kind)


# ---------------------------------------------------------------------- sweeper

STALE_AFTER = timedelta(hours=1)
STALE_ERROR = "reservation expired: the process stopped before the call was settled"


async def sweep_stale_reservations(
    sessionmaker: async_sessionmaker[AsyncSession],
    older_than: timedelta = STALE_AFTER,
    settings: Settings | None = None,
) -> int:
    """Finish reservations left open for more than an hour.

    A reservation that old almost always means the process died mid-call, possibly
    after the provider had already charged. They are settled at the estimate as
    `failed_billable` (docs/08 "fail toward counting the cost"; see docs/03).
    Returns the number of reservations finished.
    """
    cutoff = datetime.now(UTC) - older_than
    async with sessionmaker() as session:
        rows = (
            await session.execute(
                select(
                    UsageEvent.id,
                    UsageEvent.org_id,
                    UsageEvent.estimated_usd,
                    UsageEvent.created_at,
                ).where(UsageEvent.status == UsageStatus.reserved, UsageEvent.created_at < cutoff)
            )
        ).all()
    meter = Meter(sessionmaker, settings or get_settings())
    for event_id, org_id, estimate, created_at in rows:
        reservation = Reservation(event_id, org_id, month_start(created_at), estimate)
        await meter.settle_failed(reservation, STALE_ERROR)
    if rows:
        logger.warning("swept %d stale usage reservations", len(rows))
    return len(rows)


async def set_current_budget(session: AsyncSession, org_id: uuid.UUID, budget_usd: Decimal) -> None:
    """Keep this month's budget row in step when an owner changes the org budget."""
    await session.execute(
        update(OrgBudgetMonth)
        .where(OrgBudgetMonth.org_id == org_id, OrgBudgetMonth.month == month_start())
        .values(budget_usd=budget_usd)
    )
