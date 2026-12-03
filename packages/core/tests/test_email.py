import json

import httpx

from core.email import EmailMessage, send_email
from core.settings import Settings

MSG = EmailMessage(to="a@example.com", subject="Hi", html="<p>Hi</p>", text="Hi")


async def test_not_configured_sends_nothing() -> None:
    assert await send_email(MSG, settings=Settings(zeptomail_token=None)) is False


async def test_sends_zeptomail_payload() -> None:
    seen: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["auth"] = request.headers["Authorization"]
        seen["body"] = json.loads(request.content)
        return httpx.Response(201, json={"data": []})

    settings = Settings(zeptomail_token="abc123", email_from_address="no@x.com")  # type: ignore[arg-type]
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        assert await send_email(MSG, settings=settings, client=client) is True
    assert seen["auth"] == "Zoho-enczapikey abc123"
    assert seen["body"]["to"] == [{"email_address": {"address": "a@example.com"}}]
    assert seen["body"]["from"]["address"] == "no@x.com"


async def test_rejection_returns_false_without_leaking_token(caplog) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": "bad"})

    settings = Settings(zeptomail_token="Zoho-enczapikey secret-token")  # type: ignore[arg-type]
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        assert await send_email(MSG, settings=settings, client=client) is False
    assert "secret-token" not in caplog.text
