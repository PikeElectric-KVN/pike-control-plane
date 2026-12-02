from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_db, is_super_admin, require_app_config_access, require_app_member, require_org_member
from app.core.errors import ForbiddenError
from app.core.pagination import PaginatedResponse
from app.models.app_membership import AppMembership
from app.models.org import Org, OrgMembership
from app.models.user import User
from app.schemas.app import AppCreate, AppResponse, AppUpdate
from app.services.app_service import AppService

router = APIRouter()


@router.get("/orgs/{org_id}/apps", response_model=PaginatedResponse[AppResponse], tags=["apps"])
async def list_apps(
    org_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    membership: Annotated[OrgMembership, Depends(require_org_member)],
    offset: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=500),
) -> PaginatedResponse[AppResponse]:
    service = AppService(db)
    # Super admins and org admins/owners see all apps; regular members see only their own
    if is_super_admin(current_user) or membership.role in ("owner", "admin"):
        apps, total = await service.list_apps_by_org(org_id=org_id, offset=offset, limit=limit)
    else:
        apps, total = await service.list_apps_for_user(org_id=org_id, user_id=current_user.id, offset=offset, limit=limit)
    return PaginatedResponse(
        items=[AppResponse.model_validate(a) for a in apps],
        total=total,
        offset=offset,
        limit=limit,
    )


@router.post("/orgs/{org_id}/apps", response_model=AppResponse, status_code=201, tags=["apps"])
async def create_app(
    org_id: str,
    data: AppCreate,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    membership: Annotated[OrgMembership, Depends(require_org_member)],
) -> AppResponse:
    # Enforce minimum org role required to create apps. Super admins bypass
    # this gate (matching list_apps and other org routes).
    if not is_super_admin(current_user):
        org = (await db.execute(select(Org).where(Org.id == org_id))).scalar_one_or_none()
        if org:
            required = (getattr(org, "app_creation_role", "admin") or "admin").strip().lower()
            role = (membership.role or "").strip().lower()
            if required == "member":
                allowed = role in ("member", "admin", "owner")
            elif required == "owner":
                allowed = role == "owner"
            else:  # default to "admin" — also covers any unrecognized value
                allowed = role in ("admin", "owner")
            if not allowed:
                raise ForbiddenError("You don't have permission to create apps in this org")
    service = AppService(db)
    app = await service.create_app(org_id=org_id, data=data, creator_user_id=current_user.id)
    return AppResponse.model_validate(app)


@router.get("/apps/{app_id}", response_model=AppResponse, tags=["apps"])
async def get_app(
    app_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _: Annotated[AppMembership, Depends(require_app_member)],
) -> AppResponse:
    service = AppService(db)
    app = await service.get_app(app_id)
    return AppResponse.model_validate(app)


@router.patch("/apps/{app_id}", response_model=AppResponse, tags=["apps"])
async def update_app(
    app_id: str,
    data: AppUpdate,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    membership: Annotated[AppMembership, Depends(require_app_config_access)],
) -> AppResponse:
    from app.models.role import Role as RoleModel
    from app.services.permission_service import PermissionService
    from sqlalchemy import select as _select
    # Implicit admins (super admin / org owner-admin) always retain access, even
    # when their real membership row points at a non-Admin role.
    if not await PermissionService(db).has_implicit_admin(current_user.id, app_id):
        if membership.role_id:
            role = (await db.execute(_select(RoleModel).where(RoleModel.id == membership.role_id))).scalar_one_or_none()
            if role and role.name not in ("Admin",):
                raise ForbiddenError("Only app Admins can modify app settings")
    service = AppService(db)
    app = await service.update_app(app_id, data, actor_id=current_user.id)
    return AppResponse.model_validate(app)


@router.delete("/apps/{app_id}", status_code=204, tags=["apps"])
async def delete_app(
    app_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    membership: Annotated[AppMembership, Depends(require_app_config_access)],
) -> None:
    from app.models.role import Role as RoleModel
    from app.services.permission_service import PermissionService
    from sqlalchemy import select as _select
    # Implicit admins (super admin / org owner-admin) always retain access, even
    # when their real membership row points at a non-Admin role.
    if not await PermissionService(db).has_implicit_admin(current_user.id, app_id):
        if membership.role_id:
            role = (await db.execute(_select(RoleModel).where(RoleModel.id == membership.role_id))).scalar_one_or_none()
            if role and role.name not in ("Admin",):
                raise ForbiddenError("Only app Admins can delete an app")
    service = AppService(db)
    # No shard engine is needed any more: deleting an app no longer issues DDL,
    # because tables belong to the org and survive the app that referenced them.
    await service.delete_app(app_id, actor_id=current_user.id)
