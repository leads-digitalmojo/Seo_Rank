"""Invitations (docs/09): single-use, expire in 7 days, only the token hash is stored.

Accepting requires the signed-in user's email to match the invited email (decided 2026-12-03),
so a leaked link cannot be used by someone else.
"""

import hashlib
import html
import secrets
import uuid
from datetime import timedelta

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.access import CAN_MANAGE_MEMBERS, forbidden, require_member
from app.auth import CurrentUser
from app.errors import ApiError
from app.schemas import InvitationAccepted, InvitationCreate, InvitationOut
from app.services.orgs import ADMIN_ASSIGNABLE
from core.db.base import utcnow
from core.db.models import Organization, OrgInvitation, OrgMember, Profile, Role
from core.email import EmailMessage, send_email
from core.settings import get_settings

INVITE_TTL = timedelta(days=7)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def invitation_email(org_name: str, inviter: str, accept_url: str) -> EmailMessage:
    org = html.escape(org_name)
    who = html.escape(inviter)
    url = html.escape(accept_url, quote=True)
    return EmailMessage(
        to="",
        subject=f"You're invited to {org_name} on Dhrona SEO",
        html=(
            f"<p>{who} invited you to join <strong>{org}</strong> on Dhrona SEO.</p>"
            f'<p><a href="{url}">Accept the invitation</a></p>'
            "<p>The link works once and expires in 7 days. "
            "Sign in with this email address to accept.</p>"
        ),
        text=(
            f"{inviter} invited you to join {org_name} on Dhrona SEO.\n\n"
            f"Accept: {accept_url}\n\n"
            "The link works once and expires in 7 days. Sign in with this email address to accept."
        ),
    )


async def create_invitation(
    session: AsyncSession, user: CurrentUser, org_id: uuid.UUID, body: InvitationCreate
) -> InvitationOut:
    actor = await require_member(session, org_id, user, roles=CAN_MANAGE_MEMBERS)
    if actor.role == Role.admin and body.role not in ADMIN_ASSIGNABLE:
        raise forbidden()
    email = body.email.lower()

    already = await session.scalar(
        select(OrgMember.id)
        .join(Profile, Profile.id == OrgMember.user_id)
        .where(OrgMember.org_id == org_id, Profile.email == email)
    )
    if already is not None:
        raise ApiError(409, "already_member", "This person is already a member")

    # One open invitation per email: a new invite replaces the old one.
    await session.execute(
        delete(OrgInvitation).where(
            OrgInvitation.org_id == org_id,
            OrgInvitation.email == email,
            OrgInvitation.accepted_at.is_(None),
        )
    )
    token = secrets.token_urlsafe(32)
    invitation = OrgInvitation(
        id=uuid.uuid4(),
        org_id=org_id,
        email=email,
        role=body.role,
        token_hash=hash_token(token),
        invited_by=user.id,
        expires_at=utcnow() + INVITE_TTL,
    )
    session.add(invitation)
    org = await session.get(Organization, org_id)
    await session.commit()

    accept_url = f"{get_settings().app_base_url.rstrip('/')}/invite/{token}"
    message = invitation_email(org.name if org else "an organization", user.email, accept_url)
    sent = await send_email(
        EmailMessage(to=email, subject=message.subject, html=message.html, text=message.text)
    )
    return InvitationOut(
        id=invitation.id,
        email=email,
        role=invitation.role,
        expires_at=invitation.expires_at,
        email_sent=sent,
        accept_url=accept_url,
    )


async def accept_invitation(
    session: AsyncSession, user: CurrentUser, token: str
) -> InvitationAccepted:
    invitation = await session.scalar(
        select(OrgInvitation).where(OrgInvitation.token_hash == hash_token(token)).with_for_update()
    )
    if invitation is None or invitation.accepted_at is not None or invitation.expires_at < utcnow():
        raise ApiError(404, "not_found", "This invitation is not valid or has expired")
    if not user.email or user.email.lower() != invitation.email:
        raise ApiError(
            403, "invitation_email_mismatch", "Sign in with the email address that was invited"
        )

    existing = await session.scalar(
        select(OrgMember).where(OrgMember.org_id == invitation.org_id, OrgMember.user_id == user.id)
    )
    if existing is None:
        session.add(OrgMember(org_id=invitation.org_id, user_id=user.id, role=invitation.role))
        role = invitation.role
    else:
        role = existing.role
    invitation.accepted_at = utcnow()
    await session.commit()
    return InvitationAccepted(org_id=invitation.org_id, role=role)
