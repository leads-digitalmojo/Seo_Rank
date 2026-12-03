"""Request and response models (docs/05)."""

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field

from core.db.models import Role

RoleName = Literal["owner", "admin", "member", "viewer"]


class Page[T](BaseModel):
    items: list[T]
    next_cursor: str | None


class UserOut(BaseModel):
    id: uuid.UUID
    email: str
    full_name: str | None


class OrgSummary(BaseModel):
    id: uuid.UUID
    name: str
    slug: str
    role: RoleName


class MeOut(BaseModel):
    user: UserOut
    organizations: list[OrgSummary]


class OrgCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)


class OrgUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    monthly_budget_usd: Decimal | None = Field(default=None, ge=0, le=100_000, decimal_places=2)


class OrgOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    slug: str
    monthly_budget_usd: Decimal
    # Spend tracking arrives in M2 (usage ledger). Until then this is always 0.
    spent_this_month_usd: Decimal = Decimal("0")
    role: RoleName
    created_at: datetime


class MemberOut(BaseModel):
    user_id: uuid.UUID
    email: str
    full_name: str | None
    role: RoleName
    joined_at: datetime


class MemberUpdate(BaseModel):
    role: Role


class InvitationCreate(BaseModel):
    email: EmailStr
    role: Role = Role.member


class InvitationOut(BaseModel):
    id: uuid.UUID
    email: str
    role: RoleName
    expires_at: datetime
    email_sent: bool
    # Link to share manually when email is not configured or did not arrive.
    accept_url: str


class InvitationAccepted(BaseModel):
    org_id: uuid.UUID
    role: RoleName


class ProjectCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    domain: str = Field(min_length=1, max_length=300)
    country_code: str = Field(pattern=r"^[A-Za-z]{2}$")
    language_code: str = Field(pattern=r"^[A-Za-z]{2,3}$")


class ProjectUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    domain: str | None = Field(default=None, min_length=1, max_length=300)
    country_code: str | None = Field(default=None, pattern=r"^[A-Za-z]{2}$")
    language_code: str | None = Field(default=None, pattern=r"^[A-Za-z]{2,3}$")


class ProjectOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    org_id: uuid.UUID
    name: str
    domain: str
    country_code: str
    language_code: str
    created_at: datetime
    archived_at: datetime | None
