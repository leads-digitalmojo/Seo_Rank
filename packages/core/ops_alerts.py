"""Emails to the team when something in the background breaks (docs/10 "Monitoring").

Used by the worker when a job fails for the last time, and when the sweeper finds
audits whose worker died. Sent to OPS_ALERT_EMAIL (comma-separated); when that is
not set the alert is only logged. Never put secrets or customer data in the text.
"""

import html
import logging

from core.email import EmailMessage, send_email
from core.settings import Settings

logger = logging.getLogger(__name__)


async def send_ops_alert(settings: Settings, subject: str, text: str) -> int:
    """Email every address in OPS_ALERT_EMAIL. Returns how many were accepted."""
    logger.error("ops alert: %s", subject)
    addresses = [a.strip() for a in settings.ops_alert_email.split(",") if a.strip()]
    body = "".join(f"<p>{html.escape(part)}</p>" for part in text.split("\n\n"))
    sent = 0
    for address in addresses:
        message = EmailMessage(to=address, subject=f"[Dhrona SEO] {subject}", html=body, text=text)
        if await send_email(message, settings):
            sent += 1
    return sent
