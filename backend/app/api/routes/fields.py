from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import (
    ActingApp,
    acting_app_for_field,
    acting_app_for_table,
    get_current_user,
    get_db,
)
from app.core.errors import ForbiddenError
from app.core.pagination import PaginatedResponse
from app.models.app import App
from app.models.app_version import AppVersion
from app.models.user import User
from app.schemas.field import FieldCreate, FieldResponse, FieldUpdate
from app.services.field_service import FieldService
from app.services.permission_service import PermissionService

router = APIRouter()


# These routes used to resolve the table's OWNER app and check permissions against
# it, which meant a user working in app B could not touch a table owned by app A
# even though both sit in the same org. `acting_app_for_table` / `_for_field`
# replace that: permissions resolve against the app the caller is working in.


async def _require(perm: PermissionService, user_id: str, app_id: str, resource: str, action: str) -> None:
    if not await perm.check_permission(user_id, app_id, resource, action):
        raise ForbiddenError(f"You do not have '{action}' permission on '{resource}'")


async def _published_field_ids(app_id: str, table_id: str, db: AsyncSession) -> set[str] | None:
    """Return the set of field IDs present in the latest published snapshot for
    *table_id*, or None when the app has never been published (callers fall back
    to live fields in that case).  This is used to gate non-admin field access so
    draft additions are invisible until the next publish."""
    app_row = (await db.execute(
        select(App.current_version_id).where(App.id == app_id)
    )).fetchone()
    if not app_row or not app_row[0]:
        return None
    version_row = (await db.execute(
        select(AppVersion.snapshot).where(AppVersion.id == app_row[0])
    )).fetchone()
    if not version_row or not version_row[0]:
        return None
    snapshot: dict = version_row[0]
    for t in snapshot.get("tables", []):
        if t.get("id") == table_id:
            return {f["id"] for f in t.get("fields", [])}
    # Table not in snapshot at all (newly created after last publish).
    return set()


@router.get("/tables/{table_id}/fields", response_model=PaginatedResponse[FieldResponse], tags=["fields"])
async def list_fields(
    table_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    acting: Annotated[ActingApp, Depends(acting_app_for_table)],
    offset: int = Query(0, ge=0),
    limit: int = Query(500, ge=1, le=1000),
) -> PaginatedResponse[FieldResponse]:
    app_id = acting.acting
    perm = PermissionService(db)
    await _require(perm, current_user.id, app_id, "table", "view")
    service = FieldService(db, acting_app_id=app_id)
    fields, total = await service.list_fields_by_table(table_id=table_id, offset=offset, limit=limit)

    # Non-admins see only the last-published schema — draft fields added since
    # the last publish are not visible until the app is republished. Gated on the
    # ACTING app's snapshot: `publishing_service` captures every table in the org,
    # so a table a sibling app set up is in there too and is gated on this app's
    # own publish rather than disappearing for want of a snapshot entry.
    is_admin = await perm.is_app_admin(current_user.id, app_id)
    if not is_admin:
        published_ids = await _published_field_ids(app_id, table_id, db)
        if published_ids is not None:
            fields = [f for f in fields if f.id in published_ids]
            total = len(fields)

    # Annotate each field with the caller's role-level restrictions so data
    # surfaces can mask hidden values (*****) and lock read-only cells.
    # Authoring surfaces (e.g. the data-grid builder) ignore these flags.
    # Admins/super-admins are exempt — both sets come back empty for them.
    hidden = await perm.build_hidden_columns(current_user.id, app_id, table_id)
    readonly = await perm.build_readonly_columns(current_user.id, app_id, table_id)
    items: list[FieldResponse] = []
    for f in fields:
        resp = FieldResponse.model_validate(f)
        resp.restricted_hidden = f.name in hidden
        resp.restricted_readonly = f.name in readonly
        items.append(resp)
    return PaginatedResponse(
        items=items,
        total=total,
        offset=offset,
        limit=limit,
    )


@router.post("/tables/{table_id}/fields", response_model=FieldResponse, status_code=201, tags=["fields"])
async def create_field(
    table_id: str,
    data: FieldCreate,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    acting: Annotated[ActingApp, Depends(acting_app_for_table)],
) -> FieldResponse:
    app_id = acting.acting
    await _require(PermissionService(db), current_user.id, app_id, "table", "edit")
    service = FieldService(db, acting_app_id=app_id)
    field = await service.create_field(table_id=table_id, data=data, actor_id=current_user.id)
    return FieldResponse.model_validate(field)


@router.patch("/fields/{field_id}", response_model=FieldResponse, tags=["fields"])
async def update_field(
    field_id: str,
    data: FieldUpdate,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    acting: Annotated[ActingApp, Depends(acting_app_for_field)],
) -> FieldResponse:
    app_id = acting.acting
    await _require(PermissionService(db), current_user.id, app_id, "table", "edit")
    service = FieldService(db, acting_app_id=app_id)
    field = await service.update_field(field_id, data, actor_id=current_user.id)
    return FieldResponse.model_validate(field)


@router.delete("/fields/{field_id}", status_code=204, tags=["fields"])
async def delete_field(
    field_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    acting: Annotated[ActingApp, Depends(acting_app_for_field)],
) -> None:
    app_id = acting.acting
    await _require(PermissionService(db), current_user.id, app_id, "table", "edit")
    service = FieldService(db, acting_app_id=app_id)
    await service.delete_field(field_id, actor_id=current_user.id)
