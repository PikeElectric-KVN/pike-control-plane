"""DataGrid REST routes."""
from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_db, require_app_config_access, require_app_member
from app.core.errors import ForbiddenError, NotFoundError
from app.models.app_membership import AppMembership
from app.models.user import User
from app.schemas.data_grid import DataGridCreate, DataGridResponse, DataGridUpdate
from app.services.data_grid_service import DataGridService
from app.services.permission_service import PermissionService

router = APIRouter()


async def _grid_app_id(grid_id: str, db: AsyncSession) -> str:
    row = (await db.execute(
        text("SELECT app_id FROM data_grids WHERE id = :id"), {"id": grid_id},
    )).fetchone()
    return row[0] if row else ""


async def _require(perm: PermissionService, user_id: str, app_id: str, action: str) -> None:
    if not await perm.check_permission(user_id, app_id, "data_grid", action):
        raise ForbiddenError(f"You do not have '{action}' permission on data grids")


@router.get("/apps/{app_id}/data-grids", response_model=list[DataGridResponse], tags=["data-grids"])
async def list_data_grids(
    app_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _: Annotated[AppMembership, Depends(require_app_member)],
    table_id: str | None = None,
):
    await _require(PermissionService(db), current_user.id, app_id, "view")
    service = DataGridService(db)
    grids = (await service.list_for_table(table_id)) if table_id else (await service.list_grids(app_id))
    return [DataGridResponse.model_validate(g) for g in grids]


@router.post("/apps/{app_id}/data-grids", response_model=DataGridResponse, status_code=201, tags=["data-grids"])
async def create_data_grid(
    app_id: str,
    data: DataGridCreate,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _: Annotated[AppMembership, Depends(require_app_config_access)],
):
    await _require(PermissionService(db), current_user.id, app_id, "create")
    grid = await DataGridService(db).create_grid(app_id, data, actor_id=current_user.id)
    return DataGridResponse.model_validate(grid)


@router.get("/data-grids/{grid_id}", response_model=DataGridResponse, tags=["data-grids"])
async def get_data_grid(
    grid_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
):
    service = DataGridService(db)
    grid = await service.get_grid(grid_id)
    await _require(PermissionService(db), current_user.id, grid.app_id, "view")
    return DataGridResponse.model_validate(grid)


@router.put("/data-grids/{grid_id}", response_model=DataGridResponse, tags=["data-grids"])
async def update_data_grid(
    grid_id: str,
    data: DataGridUpdate,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
):
    app_id = await _grid_app_id(grid_id, db)
    if not app_id:
        raise NotFoundError(f"DataGrid {grid_id} not found")
    await _require(PermissionService(db), current_user.id, app_id, "edit")
    grid = await DataGridService(db).update_grid(grid_id, data, actor_id=current_user.id)
    return DataGridResponse.model_validate(grid)


@router.delete("/data-grids/{grid_id}", status_code=204, tags=["data-grids"])
async def delete_data_grid(
    grid_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
):
    app_id = await _grid_app_id(grid_id, db)
    if not app_id:
        raise NotFoundError(f"DataGrid {grid_id} not found")
    await _require(PermissionService(db), current_user.id, app_id, "delete")
    await DataGridService(db).delete_grid(grid_id, actor_id=current_user.id)
