import re
from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_db, require_app_config_access, require_app_member
from app.core.errors import ForbiddenError
from app.models.app_membership import AppMembership
from app.models.user import User
from app.schemas.view import ViewCreate, ViewUpdate, ViewResponse, ViewRunRequest, ViewRunResponse, ViewCountResponse
from app.services.permission_service import PermissionService
from app.services.view_service import ViewService

router = APIRouter()


async def _view_app_id(view_id: str, db: AsyncSession) -> str:
    row = (await db.execute(text("SELECT app_id FROM views WHERE id = :id"), {"id": view_id})).fetchone()
    return row[0] if row else ""


async def _require(perm: PermissionService, user_id: str, app_id: str, resource: str, action: str) -> None:
    if not await perm.check_permission(user_id, app_id, resource, action):
        raise ForbiddenError(f"You do not have '{action}' permission on '{resource}'")


async def _run_query_field_secured(
    perm: PermissionService, user_id: str, app_id: str, sql_query: str, service: ViewService
) -> ViewRunResponse:
    """Run a SQL view honouring the caller's role field-security.

    Arbitrary SQL can read a hidden column directly (``SELECT last_name``),
    under an alias (``SELECT last_name AS x``) or inside an expression
    (``substr(last_name, 1, 1)``). Output masking alone only catches the first,
    so we ALSO reject any query that references a hidden column name anywhere —
    you can't read a column's value without naming it somewhere. Hidden names
    are matched word-boundary and case-insensitively; admins/super-admins get an
    empty set and are unaffected."""
    hidden = await perm.build_hidden_columns_all_tables(user_id, app_id)
    if hidden:
        referenced = sorted(
            name for name in hidden
            if re.search(rf"\b{re.escape(name)}\b", sql_query, re.IGNORECASE)
        )
        if referenced:
            raise ForbiddenError(
                "This query references fields hidden from your role: "
                + ", ".join(referenced)
            )
    result = await service.run_query(sql_query, app_id, user_id)
    # Defense in depth — mask any output column whose name matches a hidden
    # field (e.g. `SELECT *`, which doesn't name the column in the SQL text).
    result.rows = PermissionService.mask_hidden_columns(result.rows, hidden)
    return result


@router.get("/apps/{app_id}/views", response_model=list[ViewResponse], tags=["views"])
async def list_views(
    app_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _: Annotated[AppMembership, Depends(require_app_member)],
) -> list[ViewResponse]:
    await _require(PermissionService(db), current_user.id, app_id, "view", "view")
    service = ViewService(db)
    views = await service.list_views_by_app(app_id)
    return [ViewResponse.model_validate(v) for v in views]


@router.post("/apps/{app_id}/views", response_model=ViewResponse, status_code=201, tags=["views"])
async def create_view(
    app_id: str,
    data: ViewCreate,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _: Annotated[AppMembership, Depends(require_app_config_access)],
) -> ViewResponse:
    await _require(PermissionService(db), current_user.id, app_id, "view", "edit")
    service = ViewService(db)
    view = await service.create_view(app_id=app_id, data=data)
    return ViewResponse.model_validate(view)


@router.post("/apps/{app_id}/views/run", response_model=ViewRunResponse, tags=["views"])
async def run_query(
    app_id: str,
    data: ViewRunRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _: Annotated[AppMembership, Depends(require_app_member)],
) -> ViewRunResponse:
    perm = PermissionService(db)
    await _require(perm, current_user.id, app_id, "view", "run")
    service = ViewService(db)
    return await _run_query_field_secured(perm, current_user.id, app_id, data.sql_query, service)


@router.get("/views/{view_id}", response_model=ViewResponse, tags=["views"])
async def get_view(
    view_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> ViewResponse:
    app_id = await _view_app_id(view_id, db)
    await _require(PermissionService(db), current_user.id, app_id, "view", "view")
    service = ViewService(db)
    view = await service.get_view(view_id)
    return ViewResponse.model_validate(view)


@router.patch("/views/{view_id}", response_model=ViewResponse, tags=["views"])
async def update_view(
    view_id: str,
    data: ViewUpdate,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> ViewResponse:
    app_id = await _view_app_id(view_id, db)
    await _require(PermissionService(db), current_user.id, app_id, "view", "edit")
    service = ViewService(db)
    view = await service.update_view(view_id, data)
    return ViewResponse.model_validate(view)


@router.delete("/views/{view_id}", status_code=204, tags=["views"])
async def delete_view(
    view_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> None:
    app_id = await _view_app_id(view_id, db)
    await _require(PermissionService(db), current_user.id, app_id, "view", "edit")
    service = ViewService(db)
    await service.delete_view(view_id)


@router.post("/views/{view_id}/run", response_model=ViewRunResponse, tags=["views"])
async def run_saved_view(
    view_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> ViewRunResponse:
    app_id = await _view_app_id(view_id, db)
    perm = PermissionService(db)
    await _require(perm, current_user.id, app_id, "view", "run")
    service = ViewService(db)
    view = await service.get_view(view_id)
    return await _run_query_field_secured(perm, current_user.id, app_id, view.sql_query, service)


@router.get("/views/{view_id}/count", response_model=ViewCountResponse, tags=["views"])
async def count_saved_view(
    view_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> ViewCountResponse:
    app_id = await _view_app_id(view_id, db)
    await _require(PermissionService(db), current_user.id, app_id, "view", "run")
    service = ViewService(db)
    view = await service.get_view(view_id)
    return await service.count_query(view.sql_query, app_id, current_user.id)
