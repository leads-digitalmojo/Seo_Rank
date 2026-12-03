"""Weekly reconciliation (docs/08): compare what we metered with what DataForSEO charged.

Takes a snapshot of the account (free call), then compares the account's spend since
the previous snapshot with the sum of our settled DataForSEO costs over the same
period. Exits with status 1 if they differ by more than 5%.

    make reconcile

Account spend = (lifetime deposited - balance) now, minus the same at the last
snapshot, so top-ups in between do not distort the result. Calls made with the same
DataForSEO login outside this app (dashboards, other tools) show up as a difference.
"""

import asyncio
import sys
import uuid
from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import func, select

from core.db.models import ProviderBalanceSnapshot, UsageEvent, UsageStatus
from core.db.session import create_engine, make_sessionmaker
from core.providers.dataforseo.client import DataForSeoClient
from core.providers.dataforseo.provider import DataForSeoProvider
from core.settings import get_settings
from core.usage.metering import Meter, UsageContext

TOLERANCE = Decimal("0.05")
NO_ORG = uuid.UUID(int=0)  # account_status is free and unmetered; the context is unused


async def main() -> int:
    settings = get_settings()
    engine = create_engine(settings)
    if engine is None:
        print("DATABASE_URL is not set", file=sys.stderr)
        return 2
    sessionmaker = make_sessionmaker(engine)
    try:
        provider = DataForSeoProvider(
            DataForSeoClient(settings),
            Meter(sessionmaker, settings),
            UsageContext(org_id=NO_ORG, feature="reconcile"),
        )
        account = await provider.account_status()
        if account.balance_usd is None or account.total_deposited_usd is None:
            print("DataForSEO did not return balance figures", file=sys.stderr)
            return 2
        now = datetime.now(UTC)

        async with sessionmaker() as session, session.begin():
            previous = await session.scalar(
                select(ProviderBalanceSnapshot)
                .where(ProviderBalanceSnapshot.provider == "dataforseo")
                .order_by(ProviderBalanceSnapshot.taken_at.desc())
                .limit(1)
            )
            session.add(
                ProviderBalanceSnapshot(
                    id=uuid.uuid4(),
                    provider="dataforseo",
                    balance_usd=account.balance_usd,
                    total_deposited_usd=account.total_deposited_usd,
                    taken_at=now,
                )
            )
            if previous is None:
                print(f"First snapshot saved (balance ${account.balance_usd}). Run again later.")
                return 0
            ours = await session.scalar(
                select(func.coalesce(func.sum(UsageEvent.actual_usd), 0)).where(
                    UsageEvent.provider == "dataforseo",
                    UsageEvent.status.in_([UsageStatus.settled, UsageStatus.failed_billable]),
                    UsageEvent.settled_at > previous.taken_at,
                    UsageEvent.settled_at <= now,
                )
            )

        spent_then = previous.total_deposited_usd - previous.balance_usd
        spent_now = account.total_deposited_usd - account.balance_usd
        theirs = spent_now - spent_then
        ours = Decimal(ours or 0)
        print(f"Since {previous.taken_at:%Y-%m-%d %H:%M} UTC:")
        print(f"  DataForSEO charged ${theirs:.4f}")
        print(f"  we metered         ${ours:.4f}")
        if theirs == 0 and ours == 0:
            print("  no spend; nothing to compare")
            return 0
        difference = abs(theirs - ours) / max(theirs, ours)
        print(f"  difference {difference:.1%}")
        if difference > TOLERANCE:
            print("  MORE THAN 5% APART: check for unmetered calls or wrong prices.")
            return 1
        return 0
    finally:
        await engine.dispose()


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
