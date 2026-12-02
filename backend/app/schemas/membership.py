from datetime import datetime
from typing import Optional
from pydantic import BaseModel, EmailStr


class AppMembershipCreate(BaseModel):
    user_id: str
    role_id: str
    portal_only: bool = False


class AppMembershipUpdate(BaseModel):
    role_id: Optional[str] = None
    portal_only: Optional[bool] = None


class AppMembershipResponse(BaseModel):
    id: str
    app_id: str
    user_id: str
    role_id: str
    role_name: str = ""
    user_email: str = ""
    user_full_name: str = ""
    portal_only: bool = False
    # Org owner/admin or super admin — always has builder access; portal_only
    # does not apply to them, so the UI hides the portal-only toggle for these.
    is_org_admin: bool = False
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class InviteDetailResponse(BaseModel):
    """Public invite info shown before accepting."""
    token: str
    app_id: str
    app_name: str
    role_name: str
    invitee_email: str
    status: str
    expires_at: datetime


class InviteRequest(BaseModel):
    invitee_email: EmailStr
    role_id: str


class InviteResponse(BaseModel):
    id: str
    app_id: str
    invitee_email: str
    email: str = ""
    role_id: str
    role_name: str = ""
    token: str
    status: str
    expires_at: datetime
    invited_by: Optional[str] = None
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


# ── Org-level invite schemas ──────────────────────────────────────────────────

class OrgInviteRequest(BaseModel):
    invitee_email: EmailStr
    role: str = "member"  # "member" | "admin"


class OrgInviteResponse(BaseModel):
    id: str
    org_id: str
    invitee_email: str
    role: str
    token: str
    status: str
    expires_at: datetime
    invited_by: Optional[str] = None
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


class OrgInviteDetailResponse(BaseModel):
    token: str
    org_id: str
    org_name: str
    role: str
    invitee_email: str
    status: str
    expires_at: datetime
