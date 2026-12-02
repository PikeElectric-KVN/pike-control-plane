from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import (
    get_current_user,
    get_db,
    require_app_config_access,
    require_app_member,
)
from app.models.app_membership import AppMembership
from app.models.user import User
from app.schemas.role import (
    BatchFieldPermissionsRequest,
    BatchGrantsRequest,
    BatchRowFiltersRequest,
    CloneRoleRequest,
    FieldPermissionResponse,
    PermissionGrantCreate,
    PermissionGrantResponse,
    RoleCreate,
    RoleResponse,
    RoleUpdate,
    RowSecurityFilterResponse,
)
from app.core.errors import ForbiddenError
from app.services.custom_role_service import CustomRoleService
from app.services.permission_service import PermissionService

router = APIRouter()


async def _get_role_context(role_id: str, db: AsyncSession) -> tuple[str, str]:
    """Return (app_id, org_id) for a role."""
    svc = CustomRoleService(db)
    role = await svc.get_role(role_id)
    from app.services.app_service import AppService
    app = await AppService(db).get_app(role.app_id)
    return role.app_id, app.org_id


async def _require_admin(user_id: str, app_id: str, db: AsyncSession) -> None:
    """Raise 403 unless the user has Admin-level access."""
    if not await PermissionService(db).is_app_admin(user_id, app_id):
        raise ForbiddenError("Only Admins can manage roles and permissions")


async def _require_config_member(user: User, app_id: str, db: AsyncSession) -> None:
    """Gate flat /roles/{id} READ paths the same way the app-scoped list is
    gated (require_app_config_access): app member, portal-only excluded.
    Blocks cross-tenant reads of RBAC config without hiding role detail from
    non-Admin builders, who can already see it via the roles page."""
    membership = await require_app_member(app_id, user, db)
    await require_app_config_access(app_id, user, db, membership)


# ── Role CRUD ─────────────────────────────────────────────────────────────────

@router.get("/apps/{app_id}/roles", response_model=list[RoleResponse], tags=["roles"])
async def list_roles(
    app_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _: Annotated[AppMembership, Depends(require_app_config_access)],
) -> list[RoleResponse]:
    roles = await CustomRoleService(db).list_roles_by_app(app_id)
    return [RoleResponse.model_validate(r) for r in roles]


@router.get("/roles/{role_id}", response_model=RoleResponse, tags=["roles"])
async def get_role(
    role_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> RoleResponse:
    role = await CustomRoleService(db).get_role(role_id)
    await _require_config_member(current_user, role.app_id, db)
    return RoleResponse.model_validate(role)


@router.post("/apps/{app_id}/roles", response_model=RoleResponse, status_code=201, tags=["roles"])
async def create_role(
    app_id: str,
    data: RoleCreate,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _: Annotated[AppMembership, Depends(require_app_config_access)],
) -> RoleResponse:
    await _require_admin(current_user.id, app_id, db)
    from app.services.app_service import AppService
    app = await AppService(db).get_app(app_id)
    role = await CustomRoleService(db).create_role(app_id=app_id, org_id=app.org_id, data=data, actor_id=current_user.id)
    return RoleResponse.model_validate(role)


@router.patch("/roles/{role_id}", response_model=RoleResponse, tags=["roles"])
async def update_role(
    role_id: str,
    data: RoleUpdate,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> RoleResponse:
    app_id, org_id = await _get_role_context(role_id, db)
    await _require_admin(current_user.id, app_id, db)
    updated = await CustomRoleService(db).update_role(role_id=role_id, org_id=org_id, data=data, actor_id=current_user.id)
    return RoleResponse.model_validate(updated)


@router.delete("/roles/{role_id}", status_code=204, tags=["roles"])
async def delete_role(
    role_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> None:
    app_id, org_id = await _get_role_context(role_id, db)
    await _require_admin(current_user.id, app_id, db)
    await CustomRoleService(db).delete_role(role_id, org_id=org_id, actor_id=current_user.id)


@router.post("/roles/{role_id}/clone", response_model=RoleResponse, status_code=201, tags=["roles"])
async def clone_role(
    role_id: str,
    data: CloneRoleRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> RoleResponse:
    app_id, org_id = await _get_role_context(role_id, db)
    await _require_admin(current_user.id, app_id, db)
    cloned = await CustomRoleService(db).clone_role(role_id=role_id, data=data, org_id=org_id, actor_id=current_user.id)
    return RoleResponse.model_validate(cloned)


# ── Permission Grants ─────────────────────────────────────────────────────────

@router.get("/roles/{role_id}/grants", response_model=list[PermissionGrantResponse], tags=["roles"])
async def list_grants(
    role_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> list[PermissionGrantResponse]:
    app_id, _ = await _get_role_context(role_id, db)
    await _require_config_member(current_user, app_id, db)
    grants = await CustomRoleService(db).list_grants(role_id)
    return [PermissionGrantResponse.model_validate(g) for g in grants]


@router.post("/roles/{role_id}/grants", response_model=PermissionGrantResponse, status_code=201, tags=["roles"])
async def add_grant(
    role_id: str,
    data: PermissionGrantCreate,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> PermissionGrantResponse:
    app_id, _ = await _get_role_context(role_id, db)
    await _require_admin(current_user.id, app_id, db)
    grant = await CustomRoleService(db).add_grant(role_id=role_id, data=data)
    return PermissionGrantResponse.model_validate(grant)


@router.put("/roles/{role_id}/grants", response_model=list[PermissionGrantResponse], tags=["roles"])
async def batch_set_grants(
    role_id: str,
    data: BatchGrantsRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> list[PermissionGrantResponse]:
    """Replace ALL grants for a role atomically."""
    app_id, org_id = await _get_role_context(role_id, db)
    await _require_admin(current_user.id, app_id, db)
    grants = await CustomRoleService(db).batch_set_grants(role_id=role_id, data=data, org_id=org_id, actor_id=current_user.id)
    return [PermissionGrantResponse.model_validate(g) for g in grants]


@router.delete("/grants/{grant_id}", status_code=204, tags=["roles"])
async def delete_grant(
    grant_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> None:
    # Resolve app_id from grant
    from sqlalchemy import text
    row = (await db.execute(
        text("SELECT pg.role_id FROM permission_grants pg WHERE pg.id = :id"), {"id": grant_id}
    )).fetchone()
    if row:
        app_id, _ = await _get_role_context(row[0], db)
        await _require_admin(current_user.id, app_id, db)
    await CustomRoleService(db).delete_grant(grant_id)


# ── Field Permissions ─────────────────────────────────────────────────────────

@router.get("/roles/{role_id}/field-permissions", response_model=list[FieldPermissionResponse], tags=["roles"])
async def list_field_permissions(
    role_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> list[FieldPermissionResponse]:
    app_id, _ = await _get_role_context(role_id, db)
    await _require_config_member(current_user, app_id, db)
    fps = await CustomRoleService(db).list_field_permissions(role_id)
    return [FieldPermissionResponse.model_validate(fp) for fp in fps]


@router.put("/roles/{role_id}/field-permissions", response_model=list[FieldPermissionResponse], tags=["roles"])
async def batch_set_field_permissions(
    role_id: str,
    data: BatchFieldPermissionsRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> list[FieldPermissionResponse]:
    """Replace ALL field permissions for a role atomically."""
    app_id, org_id = await _get_role_context(role_id, db)
    await _require_admin(current_user.id, app_id, db)
    fps = await CustomRoleService(db).batch_set_field_permissions(role_id=role_id, data=data, org_id=org_id, actor_id=current_user.id)
    return [FieldPermissionResponse.model_validate(fp) for fp in fps]


# ── Row Security Filters ──────────────────────────────────────────────────────

@router.get("/roles/{role_id}/row-filters", response_model=list[RowSecurityFilterResponse], tags=["roles"])
async def list_row_filters(
    role_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> list[RowSecurityFilterResponse]:
    app_id, _ = await _get_role_context(role_id, db)
    await _require_config_member(current_user, app_id, db)
    filters = await CustomRoleService(db).list_row_filters(role_id)
    return [RowSecurityFilterResponse.model_validate(f) for f in filters]


@router.put("/roles/{role_id}/row-filters", response_model=list[RowSecurityFilterResponse], tags=["roles"])
async def batch_set_row_filters(
    role_id: str,
    data: BatchRowFiltersRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> list[RowSecurityFilterResponse]:
    """Replace ALL row security filters for a role atomically."""
    app_id, org_id = await _get_role_context(role_id, db)
    await _require_admin(current_user.id, app_id, db)
    filters = await CustomRoleService(db).batch_set_row_filters(role_id=role_id, data=data, org_id=org_id, actor_id=current_user.id)
    return [RowSecurityFilterResponse.model_validate(f) for f in filters]
