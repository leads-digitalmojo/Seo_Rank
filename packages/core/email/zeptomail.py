"""Transactional email through ZeptoMail's HTTP API.

If ZEPTOMAIL_TOKEN is not set, nothing is sent and send_email returns False, so local
development works without email. The token is never logged.
"""

import logging
from dataclasses import dataclass

import httpx

from core.settings import Settings, get_settings

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class EmailMessage:
    to: str
    subject: str
    html: str
    text: str


async def send_email(
    message: EmailMessage,
    settings: Settings | None = None,
    client: httpx.AsyncClient | None = None,
) -> bool:
    """Send one email. Returns True if ZeptoMail accepted it."""
    settings = settings or get_settings()
    if settings.zeptomail_token is None:
        logger.warning("email not sent (ZEPTOMAIL_TOKEN not configured): %s", message.subject)
        return False

    token = settings.zeptomail_token.get_secret_value()
    if not token.lower().startswith("zoho-enczapikey"):
        token = f"Zoho-enczapikey {token}"
    payload = {
        "from": {"address": settings.email_from_address, "name": settings.email_from_name},
        "to": [{"email_address": {"address": message.to}}],
        "subject": message.subject,
        "htmlbody": message.html,
        "textbody": message.text,
    }
    headers = {"Authorization": token, "Accept": "application/json"}

    own_client = client is None
    http = client or httpx.AsyncClient(timeout=10.0)
    try:
        res = await http.post(settings.zeptomail_api_url, json=payload, headers=headers)
    except httpx.HTTPError as exc:
        logger.error("email send failed: %s", type(exc).__name__)
        return False
    finally:
        if own_client:
            await http.aclose()
    if res.status_code >= 300:
        logger.error("email send rejected by ZeptoMail: HTTP %s", res.status_code)
        return False
    return True
