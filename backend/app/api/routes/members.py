from datetime import datetime, timezone
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_db, is_super_admin, require_app_config_access, require_app_member
from app.core.errors import ForbiddenError
from app.core.pagination import PaginatedResponse
from app.models.app import App
from app.models.app_membership import AppMembership
from app.models.org import OrgMembership
from app.models.role import Role
from app.models.user import User
from app.schemas.membership import AppMembershipCreate, AppMembershipResponse, AppMembershipUpdate
from app.services.app_service import AppService
from app.services.membership_service import MembershipService
from app.services.permission_service import (
    AI_ACTIONS,
    AI_RESOURCE,
    DATA_ACTIONS,
    DATA_RESOURCE,
    LOOKUP_ACTIONS,
    LOOKUP_RESOURCE,
    RESOURCE_ACTIONS,
    RESOURCE_TYPES,
    VIEW_ACTIONS,
    VIEW_RESOURCE,
    PermissionService,
)

router = APIRouter()


class AppPermissionsResponse(BaseModel):
    is_admin: bool
    portal_only: bool = False  # surface gate: member is confined to the published app
    can: dict[str, dict[str, bool]]  # resource_type → { action → bool }


@router.get("/apps/{app_id}/my-membership", response_model=AppMembershipResponse, tags=["members"])
async def get_my_membership(
    app_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    membership: Annotated[AppMembership, Depends(require_app_member)],
) -> AppMembershipResponse:
    role = (
        (await db.execute(select(Role).where(Role.id == membership.role_id))).scalar_one_or_none()
        if membership.role_id else None
    )
    # Implicit admins (super admin / org owner-admin) are treated as full Admin
    # members of every app — report Admin and clear portal_only so the builder
    # UI unlocks for them regardless of any real low-privilege membership row.
    implicit_admin = await PermissionService(db).has_implicit_admin(current_user.id, app_id)
    portal_only = getattr(membership, "portal_only", False) and not implicit_admin
    now = datetime.now(timezone.utc)
    return AppMembershipResponse(
        id=membership.id,
        app_id=app_id,
        user_id=current_user.id,
        role_id=membership.role_id or "",
        role_name="Admin" if implicit_admin else (role.name if role else ""),
        user_email=current_user.email,
        user_full_name=current_user.full_name,
        portal_only=portal_only,
        created_at=membership.created_at or now,
        updated_at=membership.updated_at or now,
    )


@router.get("/apps/{app_id}/my-permissions", response_model=AppPermissionsResponse, tags=["members"])
async def get_my_permissions(
    app_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    membership: Annotated[AppMembership, Depends(require_app_member)],
    table_id: str | None = Query(None),
) -> AppPermissionsResponse:
    perm = PermissionService(db)
    is_admin = await perm.is_app_admin(current_user.id, app_id)

    can: dict[str, dict[str, bool]] = {}
    for resource in RESOURCE_TYPES:
        can[resource] = {}
        actions = LOOKUP_ACTIONS if resource == LOOKUP_RESOURCE else RESOURCE_ACTIONS
        for action in actions:
            can[resource][action] = await perm.check_permission(current_user.id, app_id, resource, action)
    # Record permissions are stored per-table (resource_id = table_id). When a
    # table_id is supplied, resolve record actions against that specific table so
    # callers (e.g. a grid's create button) reflect table-scoped grants.
    can[DATA_RESOURCE] = {}
    for action in DATA_ACTIONS:
        can[DATA_RESOURCE][action] = await perm.check_permission(
            current_user.id, app_id, DATA_RESOURCE, action, table_id
        )
    can[VIEW_RESOURCE] = {}
    for action in VIEW_ACTIONS:
        can[VIEW_RESOURCE][action] = await perm.check_permission(current_user.id, app_id, VIEW_RESOURCE, action)
    can[AI_RESOURCE] = {}
    for action in AI_ACTIONS:
        can[AI_RESOURCE][action] = await perm.check_permission(current_user.id, app_id, AI_RESOURCE, action)

    portal_only = getattr(membership, "portal_only", False)
    if portal_only and await perm.has_implicit_admin(current_user.id, app_id):
        portal_only = False

    return AppPermissionsResponse(
        is_admin=is_admin,
        portal_only=portal_only,
        can=can,
    )


@router.get(
    "/apps/{app_id}/members",
    response_model=PaginatedResponse[AppMembershipResponse],
    tags=["members"],
)
async def list_members(
    app_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _: Annotated[AppMembership, Depends(require_app_member)],
    offset: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=500),
) -> PaginatedResponse[AppMembershipResponse]:
    service = MembershipService(db)
    members, total = await service.list_members(app_id=app_id, offset=offset, limit=limit)

    # Batch-fetch users and roles for enrichment
    user_ids = list({m.user_id for m in members})
    role_ids = list({m.role_id for m in members})
    users_map: dict[str, User] = {}
    roles_map: dict[str, Role] = {}
    if user_ids:
        res = await db.execute(select(User).where(User.id.in_(user_ids)))
        for u in res.scalars().all():
            users_map[u.id] = u
    if role_ids:
        res = await db.execute(select(Role).where(Role.id.in_(role_ids)))
        for r in res.scalars().all():
            roles_map[r.id] = r

    # Resolve which members are org owners/admins — they always retain builder
    # access, so the UI hides the portal-only toggle for them. One batch query
    # over this app's org; super admins (DB flag or SUPER_ADMIN_EMAILS) are
    # folded in via is_super_admin().
    org_admin_ids: set[str] = set()
    if user_ids:
        org_id = (await db.execute(select(App.org_id).where(App.id == app_id))).scalar_one_or_none()
        if org_id:
            rows = await db.execute(
                select(OrgMembership.user_id, OrgMembership.role).where(
                    OrgMembership.org_id == org_id,
                    OrgMembership.user_id.in_(user_ids),
                )
            )
            org_admin_ids = {uid for uid, role in rows.all() if role in ("owner", "admin")}

    items = []
    for m in members:
        user = users_map.get(m.user_id)
        role = roles_map.get(m.role_id)
        is_org_admin = (is_super_admin(user) if user else False) or m.user_id in org_admin_ids
        items.append(AppMembershipResponse(
            id=m.id,
            app_id=m.app_id,
            user_id=m.user_id,
            role_id=m.role_id,
            role_name=role.name if role else "",
            user_email=user.email if user else "",
            user_full_name=user.full_name if user else "",
            portal_only=getattr(m, "portal_only", False),
            is_org_admin=is_org_admin,
            created_at=m.created_at,
            updated_at=m.updated_at,
        ))

    return PaginatedResponse(items=items, total=total, offset=offset, limit=limit)


@router.post(
    "/apps/{app_id}/members",
    response_model=AppMembershipResponse,
    status_code=201,
    tags=["members"],
)
async def add_member(
    app_id: str,
    data: AppMembershipCreate,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _: Annotated[AppMembership, Depends(require_app_config_access)],
) -> AppMembershipResponse:
    if not await PermissionService(db).is_app_admin(current_user.id, app_id):
        raise ForbiddenError("Only Admins can add members")

    app = await AppService(db).get_app(app_id)

    # Through the service, not the repository: granting app access is the most
    # security-relevant administrative action here, and `add_member` is what
    # emits MEMBER_ADDED. Inlining the repository call (and its duplicate check)
    # left this route the only one of the three with no audit trail.
    membership = await MembershipService(db).add_member(
        app_id=app_id,
        org_id=app.org_id,
        user_id=data.user_id,
        role_id=data.role_id,
        actor_id=current_user.id,
        portal_only=data.portal_only,
    )

    user = (await db.execute(select(User).where(User.id == data.user_id))).scalar_one_or_none()
    role = (await db.execute(select(Role).where(Role.id == data.role_id))).scalar_one_or_none()
    return AppMembershipResponse(
        id=membership.id,
        app_id=membership.app_id,
        user_id=membership.user_id,
        role_id=membership.role_id,
        role_name=role.name if role else "",
        user_email=user.email if user else "",
        user_full_name=user.full_name if user else "",
        portal_only=getattr(membership, "portal_only", False),
        created_at=membership.created_at,
        updated_at=membership.updated_at,
    )


@router.patch(
    "/apps/{app_id}/members/{user_id}",
    response_model=AppMembershipResponse,
    tags=["members"],
)
async def update_member(
    app_id: str,
    user_id: str,
    data: AppMembershipUpdate,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _: Annotated[AppMembership, Depends(require_app_config_access)],
) -> AppMembershipResponse:
    if not await PermissionService(db).is_app_admin(current_user.id, app_id):
        raise ForbiddenError("Only Admins can change member roles")
    app_service = AppService(db)
    app = await app_service.get_app(app_id)

    service = MembershipService(db)
    membership = await service.update_member_role(
        app_id=app_id,
        org_id=app.org_id,
        user_id=user_id,
        role_id=data.role_id,
        portal_only=data.portal_only,
        actor_id=current_user.id,
    )
    return AppMembershipResponse.model_validate(membership)


@router.delete("/apps/{app_id}/members/{user_id}", status_code=204, tags=["members"])
async def remove_member(
    app_id: str,
    user_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _: Annotated[AppMembership, Depends(require_app_config_access)],
) -> None:
    if not await PermissionService(db).is_app_admin(current_user.id, app_id):
        raise ForbiddenError("Only Admins can remove members")
    app_service = AppService(db)
    app = await app_service.get_app(app_id)

    service = MembershipService(db)
    await service.remove_member(
        app_id=app_id,
        org_id=app.org_id,
        user_id=user_id,
        actor_id=current_user.id,
    )
