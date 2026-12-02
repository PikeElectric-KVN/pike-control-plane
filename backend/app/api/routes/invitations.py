from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_db, require_app_config_access, require_org_member
from app.core.errors import ForbiddenError
from app.core.pagination import PaginatedResponse
from app.models.app_membership import AppMembership
from app.models.org import OrgMembership
from app.models.role import Role
from app.models.user import User
from app.schemas.membership import (
    AppMembershipResponse, InviteDetailResponse, InviteRequest, InviteResponse,
    OrgInviteRequest, OrgInviteResponse, OrgInviteDetailResponse,
)
from app.services.app_service import AppService
from app.services.invitation_service import InvitationService
from app.services.org_invitation_service import OrgInvitationService
from app.services.permission_service import PermissionService

router = APIRouter()


@router.get(
    "/apps/{app_id}/invitations",
    response_model=PaginatedResponse[InviteResponse],
    tags=["invitations"],
)
async def list_invitations(
    app_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _: Annotated[AppMembership, Depends(require_app_config_access)],
    offset: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=500),
) -> PaginatedResponse[InviteResponse]:
    service = InvitationService(db)
    invites, total = await service.list_invites(app_id=app_id, offset=offset, limit=limit)

    # Batch-fetch roles for enrichment
    role_ids = list({i.role_id for i in invites})
    roles_map: dict[str, Role] = {}
    if role_ids:
        res = await db.execute(select(Role).where(Role.id.in_(role_ids)))
        for r in res.scalars().all():
            roles_map[r.id] = r

    items = []
    for i in invites:
        role = roles_map.get(i.role_id)
        items.append(InviteResponse(
            id=i.id,
            app_id=i.app_id,
            invitee_email=i.invitee_email,
            email=i.invitee_email,
            role_id=i.role_id,
            role_name=role.name if role else "",
            token=i.token,
            status=i.status,
            expires_at=i.expires_at,
            invited_by=i.invited_by,
            created_at=i.created_at,
            updated_at=i.updated_at,
        ))

    return PaginatedResponse(items=items, total=total, offset=offset, limit=limit)


@router.post(
    "/apps/{app_id}/invitations",
    response_model=InviteResponse,
    status_code=201,
    tags=["invitations"],
)
async def send_invitation(
    app_id: str,
    data: InviteRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _: Annotated[AppMembership, Depends(require_app_config_access)],
) -> InviteResponse:
    if not await PermissionService(db).is_app_admin(current_user.id, app_id):
        raise ForbiddenError("Only Admins can send invitations")
    app_service = AppService(db)
    app = await app_service.get_app(app_id)

    service = InvitationService(db)
    invite = await service.send_invite(
        app_id=app_id,
        org_id=app.org_id,
        data=data,
        invited_by=current_user.id,
    )
    return InviteResponse.model_validate(invite)


@router.delete(
    "/apps/{app_id}/invitations/{invite_id}",
    status_code=204,
    tags=["invitations"],
)
async def cancel_invitation(
    app_id: str,
    invite_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _: Annotated[AppMembership, Depends(require_app_config_access)],
) -> None:
    if not await PermissionService(db).is_app_admin(current_user.id, app_id):
        raise ForbiddenError("Only Admins can cancel invitations")
    app_service = AppService(db)
    app = await app_service.get_app(app_id)

    service = InvitationService(db)
    await service.cancel_invite(
        invite_id=invite_id, org_id=app.org_id, actor_id=current_user.id, app_id=app_id,
    )


@router.get(
    "/invitations/{token}",
    response_model=InviteDetailResponse,
    tags=["invitations"],
)
async def get_invite_detail(
    token: str,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> InviteDetailResponse:
    """Public endpoint — returns invite details so the UI can show app/role before accepting."""
    from sqlalchemy import text
    service = InvitationService(db)
    invite_repo = service.invite_repo
    invite = await invite_repo.get_by_token(token)
    if not invite:
        from app.core.errors import NotFoundError
        raise NotFoundError("Invite not found")

    # Fetch app name and role name
    app_row = await db.execute(text("SELECT name FROM apps WHERE id = :id"), {"id": invite.app_id})
    app_name = (app_row.fetchone() or ("Unknown App",))[0]

    role_row = await db.execute(text("SELECT name FROM roles WHERE id = :id"), {"id": invite.role_id})
    role_name = (role_row.fetchone() or ("Unknown Role",))[0]

    return InviteDetailResponse(
        token=invite.token,
        app_id=invite.app_id,
        app_name=app_name,
        role_name=role_name,
        invitee_email=invite.invitee_email,
        status=invite.status,
        expires_at=invite.expires_at,
    )


@router.post(
    "/invitations/{token}/accept",
    response_model=AppMembershipResponse,
    tags=["invitations"],
)
async def accept_invitation(
    token: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> AppMembershipResponse:
    service = InvitationService(db)
    membership = await service.accept_invite(
        token=token, user_id=current_user.id, user_email=current_user.email,
    )
    return AppMembershipResponse.model_validate(membership)


# ── Org-level invitations ─────────────────────────────────────────────────────

@router.get(
    "/orgs/{org_id}/invitations",
    response_model=list[OrgInviteResponse],
    tags=["invitations"],
)
async def list_org_invitations(
    org_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    membership: Annotated[OrgMembership, Depends(require_org_member)],
    offset: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
) -> list[OrgInviteResponse]:
    if membership.role not in ("owner", "admin"):
        raise ForbiddenError("Only org admins can view invitations")
    service = OrgInvitationService(db)
    invites, _ = await service.list_invites(org_id=org_id, offset=offset, limit=limit)
    return [OrgInviteResponse.model_validate(i) for i in invites]


@router.post(
    "/orgs/{org_id}/invitations",
    response_model=OrgInviteResponse,
    status_code=201,
    tags=["invitations"],
)
async def send_org_invitation(
    org_id: str,
    data: OrgInviteRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    membership: Annotated[OrgMembership, Depends(require_org_member)],
) -> OrgInviteResponse:
    if membership.role not in ("owner", "admin"):
        raise ForbiddenError("Only org admins can send invitations")
    org_row = (await db.execute(text("SELECT name FROM orgs WHERE id = :id"), {"id": org_id})).fetchone()
    org_name = org_row[0] if org_row else "Your Organization"
    service = OrgInvitationService(db)
    invite = await service.send_invite(
        org_id=org_id,
        org_name=org_name,
        invitee_email=data.invitee_email,
        role=data.role,
        invited_by=current_user.id,
    )
    return OrgInviteResponse.model_validate(invite)


@router.delete(
    "/orgs/{org_id}/invitations/{invite_id}",
    status_code=204,
    tags=["invitations"],
)
async def cancel_org_invitation(
    org_id: str,
    invite_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    membership: Annotated[OrgMembership, Depends(require_org_member)],
) -> None:
    if membership.role not in ("owner", "admin"):
        raise ForbiddenError("Only org admins can cancel invitations")
    service = OrgInvitationService(db)
    await service.cancel_invite(invite_id=invite_id)


@router.get(
    "/org-invitations/{token}",
    response_model=OrgInviteDetailResponse,
    tags=["invitations"],
)
async def get_org_invite_detail(
    token: str,
    db: Annotated[AsyncSession, Depends(get_db)],
) -> OrgInviteDetailResponse:
    """Public endpoint — returns org invite details before accepting."""
    from app.core.errors import NotFoundError
    service = OrgInvitationService(db)
    invite = await service.get_by_token(token)
    if not invite:
        raise NotFoundError("Invite not found")
    org_row = (await db.execute(text("SELECT name FROM orgs WHERE id = :id"), {"id": invite.org_id})).fetchone()
    org_name = org_row[0] if org_row else "Unknown Organization"
    return OrgInviteDetailResponse(
        token=invite.token,
        org_id=invite.org_id,
        org_name=org_name,
        role=invite.role,
        invitee_email=invite.invitee_email,
        status=invite.status,
        expires_at=invite.expires_at,
    )


@router.post(
    "/org-invitations/{token}/accept",
    tags=["invitations"],
)
async def accept_org_invitation(
    token: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> dict:
    service = OrgInvitationService(db)
    membership = await service.accept_invite(
        token=token, user_id=current_user.id, user_email=current_user.email,
    )
    return {"org_id": membership.org_id, "role": membership.role}
