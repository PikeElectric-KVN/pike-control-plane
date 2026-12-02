from typing import Annotated, List
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import ActingApp, acting_app_for_table, get_current_user, get_db
from app.core.errors import ForbiddenError, ValidationError
from app.models.saved_view import TableSavedView
from app.models.user import User
from app.services.permission_service import PermissionService

router = APIRouter()


async def _require_table_member(db: AsyncSession, user_id: str, table_id: str, app_id: str) -> None:
    """Require table:view in the app the caller is acting as. Saved views are
    exercised by end users of every role (including in the published portal), so
    membership-level access is the gate — the point is to stop cross-tenant
    reads/writes by table id, not to restrict roles in-app.

    `app_id` is the ACTING app (`ActingApp.acting`), not the table's owner: a
    table is visible to every app in its org, and the caller's roles live on the
    app they are working in."""
    if not await PermissionService(db).check_permission(user_id, app_id, "table", "view", table_id):
        raise ForbiddenError("You do not have access to this table")


class SavedViewConfig(BaseModel):
    view_type: str = "grid"
    # The grid now sends a list of column conditions
    # ([{"col","op","value"|"values"|"value2"}, ...]). Older views stored a
    # {column: text} dict, so both shapes are accepted and stored verbatim —
    # the frontend normalises whichever it reads back.
    filters: list[dict] | dict = {}
    sort_col: str | None = None
    sort_dir: str = "asc"
    hidden_cols: list[str] = []
    # Display order of columns as a list of field IDs. Persisted alongside
    # hidden_cols so loading a view restores the exact column layout the
    # user saved — without this declared on the Pydantic model, Pydantic
    # silently strips it from the payload and the order reverts to the
    # server's `display_order` on next load.
    col_order: list[str] | None = None
    # Column widths keyed by field name. Same story as col_order: the grid has
    # always sent these, but with no field declared here `model_dump()` dropped
    # them, so a resized column never survived a reload.
    col_widths: dict[str, float] | None = None


class SavedViewCreate(BaseModel):
    name: str
    config: SavedViewConfig
    is_default: bool = False


class SavedViewUpdate(BaseModel):
    name: str | None = None
    config: SavedViewConfig | None = None
    is_default: bool | None = None


class SavedViewResponse(BaseModel):
    id: str
    table_id: str
    app_id: str
    name: str
    config: dict
    is_default: bool
    created_by: str | None
    created_at: datetime
    updated_at: datetime

    model_config = {"from_attributes": True}


async def _clear_defaults(
    db: AsyncSession, table_id: str, app_id: str, exclude_id: str | None = None
) -> None:
    """Clear is_default on this app's views of the table, except the given id.

    Scoped to one app: views are per-app configuration, so two apps sharing an
    org's table each keep their own default rather than clobbering each other's.
    """
    stmt = (
        update(TableSavedView)
        .where(TableSavedView.table_id == table_id, TableSavedView.app_id == app_id)
        .values(is_default=False)
    )
    if exclude_id:
        stmt = stmt.where(TableSavedView.id != exclude_id)
    await db.execute(stmt)


@router.get("/tables/{table_id}/views", response_model=List[SavedViewResponse], tags=["saved-views"])
async def list_saved_views(
    table_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    acting: Annotated[ActingApp, Depends(acting_app_for_table)],
) -> List[SavedViewResponse]:
    await _require_table_member(db, current_user.id, table_id, acting.acting)
    # Only this app's views. A shared table can be used by several apps in the
    # org, each with its own filters, column order and default — one app's
    # layout choices are not the other's. Callers with no `X-Pike-App-Id` act as
    # the owner, so the owning app still sees exactly what it saw before.
    result = await db.execute(
        select(TableSavedView)
        .where(TableSavedView.table_id == table_id, TableSavedView.app_id == acting.acting)
        .order_by(TableSavedView.created_at)
    )
    views = result.scalars().all()
    return [SavedViewResponse.model_validate(v) for v in views]


@router.post("/tables/{table_id}/views", response_model=SavedViewResponse, status_code=201, tags=["saved-views"])
async def create_saved_view(
    table_id: str,
    data: SavedViewCreate,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    acting: Annotated[ActingApp, Depends(acting_app_for_table)],
) -> SavedViewResponse:
    await _require_table_member(db, current_user.id, table_id, acting.acting)
    if acting.acting is None:
        # Views are per-app configuration; acting as the org there is no app
        # to file one under.
        raise ValidationError("Saved views belong to an app — create an app in this org to save views.")

    if data.is_default:
        await _clear_defaults(db, table_id, acting.acting)

    view = TableSavedView(
        table_id=table_id,
        # The app that made the view, not the table's owner — otherwise a view
        # saved from app B would file itself under app A and vanish from B.
        app_id=acting.acting,
        name=data.name,
        config=data.config.model_dump(),
        is_default=data.is_default,
        created_by=current_user.id,
    )
    db.add(view)
    await db.commit()
    await db.refresh(view)
    return SavedViewResponse.model_validate(view)


@router.patch("/tables/{table_id}/views/{view_id}", response_model=SavedViewResponse, tags=["saved-views"])
async def update_saved_view(
    table_id: str,
    view_id: str,
    data: SavedViewUpdate,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    acting: Annotated[ActingApp, Depends(acting_app_for_table)],
) -> SavedViewResponse:
    await _require_table_member(db, current_user.id, table_id, acting.acting)
    result = await db.execute(
        select(TableSavedView).where(
            TableSavedView.id == view_id,
            TableSavedView.table_id == table_id,
            TableSavedView.app_id == acting.acting,
        )
    )
    view = result.scalar_one_or_none()
    if view is None:
        raise HTTPException(status_code=404, detail="Saved view not found")

    if data.name is not None:
        view.name = data.name
    if data.config is not None:
        view.config = data.config.model_dump()
    if data.is_default is not None:
        if data.is_default:
            await _clear_defaults(db, table_id, acting.acting, exclude_id=view_id)
        view.is_default = data.is_default
    view.updated_at = datetime.utcnow()
    await db.commit()
    await db.refresh(view)
    return SavedViewResponse.model_validate(view)


@router.delete("/tables/{table_id}/views/{view_id}", status_code=204, tags=["saved-views"])
async def delete_saved_view(
    table_id: str,
    view_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    acting: Annotated[ActingApp, Depends(acting_app_for_table)],
) -> None:
    await _require_table_member(db, current_user.id, table_id, acting.acting)
    result = await db.execute(
        select(TableSavedView).where(
            TableSavedView.id == view_id,
            TableSavedView.table_id == table_id,
            TableSavedView.app_id == acting.acting,
        )
    )
    view = result.scalar_one_or_none()
    if view is None:
        raise HTTPException(status_code=404, detail="Saved view not found")

    await db.delete(view)
    await db.commit()
