from datetime import timedelta

import httpx
import psycopg

from app.services import invitations as invitations_module
from core.email import EmailMessage

from .test_orgs import create_org


def token_of(invite: dict) -> str:
    return invite["accept_url"].rsplit("/", 1)[-1]


async def invite(api, owner, org_id, email, role="member") -> httpx.Response:
    return await api.post(
        f"/api/orgs/{org_id}/invitations",
        json={"email": email, "role": role},
        headers=owner.headers,
    )


async def test_invite_sends_email_and_accept_joins(api, make_user, monkeypatch) -> None:
    sent: list[EmailMessage] = []

    async def fake_send(message: EmailMessage, *a, **k) -> bool:
        sent.append(message)
        return True

    monkeypatch.setattr(invitations_module, "send_email", fake_send)
    owner, guest = make_user(), make_user("Guest@Example.com")
    org = await create_org(api, owner, "Dhrona <AI>")
    res = await invite(api, owner, org["id"], "GUEST@example.com", "viewer")
    assert res.status_code == 201
    body = res.json()
    assert body["email_sent"] is True and body["email"] == "guest@example.com"
    assert len(sent) == 1 and sent[0].to == "guest@example.com"
    assert body["accept_url"] in sent[0].text
    assert "Dhrona &lt;AI&gt;" in sent[0].html  # org name is escaped in HTML

    res = await api.post(f"/api/invitations/{token_of(body)}/accept", headers=guest.headers)
    assert res.status_code == 200 and res.json() == {"org_id": org["id"], "role": "viewer"}
    me = (await api.get("/api/me", headers=guest.headers)).json()
    assert me["organizations"][0]["id"] == org["id"]


async def test_email_not_configured_still_returns_link(api, make_user) -> None:
    owner = make_user()
    org = await create_org(api, owner)
    res = await invite(api, owner, org["id"], "someone@example.com")
    assert res.status_code == 201
    assert res.json()["email_sent"] is False
    assert res.json()["accept_url"].startswith("http://localhost:3000/invite/")


async def test_accept_requires_matching_email(api, make_user) -> None:
    owner, intruder = make_user(), make_user("intruder@example.com")
    org = await create_org(api, owner)
    body = (await invite(api, owner, org["id"], "invited@example.com")).json()
    res = await api.post(f"/api/invitations/{token_of(body)}/accept", headers=intruder.headers)
    assert res.status_code == 403 and res.json()["error"]["code"] == "invitation_email_mismatch"


async def test_invitation_is_single_use(api, make_user) -> None:
    owner, guest = make_user(), make_user("guest@example.com")
    org = await create_org(api, owner)
    body = (await invite(api, owner, org["id"], guest.email)).json()
    assert (
        await api.post(f"/api/invitations/{token_of(body)}/accept", headers=guest.headers)
    ).status_code == 200
    assert (
        await api.post(f"/api/invitations/{token_of(body)}/accept", headers=guest.headers)
    ).status_code == 404


async def test_expired_invitation_rejected(api, make_user, db) -> None:
    owner, guest = make_user(), make_user("late@example.com")
    org = await create_org(api, owner)
    body = (await invite(api, owner, org["id"], guest.email)).json()
    with psycopg.connect(db, autocommit=True) as conn:
        conn.execute("UPDATE org_invitations SET expires_at = now() - %s", (timedelta(minutes=1),))
    assert (
        await api.post(f"/api/invitations/{token_of(body)}/accept", headers=guest.headers)
    ).status_code == 404


async def test_unknown_token_rejected(api, make_user) -> None:
    user = make_user()
    assert (
        await api.post("/api/invitations/not-a-token/accept", headers=user.headers)
    ).status_code == 404


async def test_reinvite_replaces_old_link(api, make_user) -> None:
    owner, guest = make_user(), make_user("again@example.com")
    org = await create_org(api, owner)
    first = (await invite(api, owner, org["id"], guest.email)).json()
    second = (await invite(api, owner, org["id"], guest.email)).json()
    assert (
        await api.post(f"/api/invitations/{token_of(first)}/accept", headers=guest.headers)
    ).status_code == 404
    assert (
        await api.post(f"/api/invitations/{token_of(second)}/accept", headers=guest.headers)
    ).status_code == 200


async def test_inviting_existing_member_conflicts(api, make_user) -> None:
    owner = make_user()
    org = await create_org(api, owner)
    await api.get("/api/me", headers=owner.headers)
    res = await invite(api, owner, org["id"], owner.email)
    assert res.status_code == 409 and res.json()["error"]["code"] == "already_member"


async def test_only_token_hash_is_stored(api, make_user, db) -> None:
    owner = make_user()
    org = await create_org(api, owner)
    body = (await invite(api, owner, org["id"], "hash@example.com")).json()
    with psycopg.connect(db) as conn:
        stored = conn.execute("SELECT token_hash FROM org_invitations").fetchone()[0]
    assert stored != token_of(body) and len(stored) == 64
