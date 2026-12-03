"""Budget alert emails to org owners (docs/08: warn at 80%, alert at 25% in one day)."""

import html
import logging
import re

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from core.db.models import Organization, OrgMember, Profile, Role
from core.email.zeptomail import EmailMessage, send_email
from core.settings import Settings, get_settings
from core.usage.metering import AlertHandler, BudgetAlert

logger = logging.getLogger(__name__)


def owner_email_alerts(
    sessionmaker: async_sessionmaker[AsyncSession], settings: Settings | None = None
) -> AlertHandler:
    """Build an alert handler that emails every owner of the org."""
    settings = settings or get_settings()

    async def handle(alert: BudgetAlert) -> None:
        async with sessionmaker() as session:
            org = await session.get(Organization, alert.org_id)
            emails = (
                await session.scalars(
                    select(Profile.email)
                    .join(OrgMember, OrgMember.user_id == Profile.id)
                    .where(OrgMember.org_id == alert.org_id, OrgMember.role == Role.owner)
                )
            ).all()
        if org is None or not emails:
            return
        subject, body = _message(alert, org.name, f"{settings.app_base_url}/app/{org.id}/usage")
        for email in emails:
            await send_email(
                EmailMessage(to=email, subject=subject, html=body, text=_strip(body)), settings
            )

    return handle


def _message(alert: BudgetAlert, org_name: str, usage_url: str) -> tuple[str, str]:
    name = html.escape(org_name)
    spent = f"${alert.spent_usd:.2f}"
    budget = f"${alert.budget_usd:.2f}"
    if alert.kind == "budget_80":
        subject = f"{org_name}: 80% of this month's SEO data budget used"
        lead = f"{name} has used {spent} of its {budget} monthly budget."
        rest = "Paid tools stop working when the budget is reached. An owner can raise it."
    else:
        subject = f"{org_name}: high SEO data spend today"
        lead = f"{name} has spent {spent} today, a quarter or more of its {budget} monthly budget."
        rest = "Check the usage page to see which feature is spending."
    body = (
        f"<p>{lead}</p><p>{rest}</p>"
        f'<p><a href="{html.escape(usage_url)}">Open the usage page</a></p>'
    )
    return subject, body


def _strip(body: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", " ", body)).strip()
