"""DataGrid CRUD + the helper that pulls the configured grid's effective view.

Effective-view resolution (called when rendering a grid):
  1. If the caller passed an explicit `saved_view_id`, use it.
  2. Else fall back to `DataGrid.default_view_id`.
  3. Else fall back to the table's `is_default=True` saved view.
  4. Else return None — the grid renders with no view-level overrides
     (just the column overrides on the DataGrid itself).
"""
from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit.emitter import emit_event
from app.audit.events import EventCategory, EventType
from app.core.errors import NotFoundError, ValidationError
from app.models.data_grid import DataGrid
from app.models.saved_view import TableSavedView
from app.repositories.table_repo import TableRepository
from app.schemas.data_grid import DataGridCreate, DataGridUpdate

# System/audit columns hidden by default on a new grid — most grids don't need
# them on screen. Users can re-show any of these in the grid builder (the Eye
# toggle drops the `hidden` flag). Only applied to columns the caller didn't
# already configure, so imported/templated grids keep their own overrides.
DEFAULT_HIDDEN_SYSTEM_COLUMNS = (
    "id", "created_at", "updated_at", "created_by", "updated_by", "created_on", "updated_on",
)


class DataGridService:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def list_grids(self, app_id: str) -> list[DataGrid]:
        return (await self.db.execute(
            select(DataGrid).where(DataGrid.app_id == app_id).order_by(DataGrid.name)
        )).scalars().all()

    async def list_for_table(self, table_id: str) -> list[DataGrid]:
        return (await self.db.execute(
            select(DataGrid).where(DataGrid.table_id == table_id).order_by(DataGrid.name)
        )).scalars().all()

    async def get_grid(self, grid_id: str) -> DataGrid:
        grid = await self.db.get(DataGrid, grid_id)
        if not grid:
            raise NotFoundError(f"DataGrid {grid_id} not found")
        return grid

    async def create_grid(
        self, app_id: str, data: DataGridCreate, actor_id: str | None,
    ) -> DataGrid:
        if not data.name.strip():
            raise ValidationError("DataGrid name is required")
        # Verify the app may reference the table. Org-wide, not owner-only: apps
        # in an org share one schema and one shard, so binding a grid to a
        # sibling app's table is ordinary. Only a table from ANOTHER org is
        # rejected — that would cross a tenant and a shard boundary.
        if not await TableRepository(self.db).is_accessible_by_app(app_id, data.table_id):
            raise ValidationError(
                "Table is not in this app's organization — cannot bind a DataGrid to it."
            )
        save_mode = (data.save_mode or "batch").strip()
        if save_mode not in ("cell", "row", "batch"):
            raise ValidationError(
                f"Invalid save_mode {save_mode!r}. Allowed: cell, row, batch."
            )
        # Hide system/audit columns by default — but only those the caller
        # didn't already configure, so an explicit override (incl. an explicit
        # un-hide) always wins.
        column_overrides = dict(data.column_overrides or {})
        for col in DEFAULT_HIDDEN_SYSTEM_COLUMNS:
            if col not in column_overrides:
                column_overrides[col] = {"hidden": True}
        grid = DataGrid(
            id=str(uuid.uuid4()),
            app_id=app_id,
            table_id=data.table_id,
            default_view_id=data.default_view_id,
            name=data.name.strip(),
            description=data.description,
            column_overrides=column_overrides,
            is_editable=data.is_editable,
            save_mode=save_mode,
            freeze_first_column=bool(data.freeze_first_column),
            show_totals_row=bool(data.show_totals_row),
            created_at=datetime.utcnow(),
            updated_at=datetime.utcnow(),
        )
        self.db.add(grid)
        await self.db.commit()
        await self.db.refresh(grid)
        org_id = await self._org_id(app_id)
        await emit_event(
            db=self.db, org_id=org_id, event_category=EventCategory.ADMIN,
            event_type=EventType.DATA_GRID_CREATED, actor_id=actor_id, app_id=app_id,
            resource_type="data_grid", resource_id=grid.id, after={"name": grid.name},
        )
        return grid

    async def update_grid(
        self, grid_id: str, data: DataGridUpdate, actor_id: str | None,
    ) -> DataGrid:
        grid = await self.get_grid(grid_id)
        before = {"name": grid.name}
        if data.name is not None:
            grid.name = data.name.strip()
        if data.description is not None:
            grid.description = data.description
        if data.default_view_id is not None:
            grid.default_view_id = data.default_view_id or None
        if data.column_overrides is not None:
            grid.column_overrides = data.column_overrides
        if data.is_editable is not None:
            grid.is_editable = data.is_editable
        if data.save_mode is not None:
            sm = data.save_mode.strip()
            if sm not in ("cell", "row", "batch"):
                raise ValidationError(
                    f"Invalid save_mode {sm!r}. Allowed: cell, row, batch."
                )
            grid.save_mode = sm
        if data.freeze_first_column is not None:
            grid.freeze_first_column = data.freeze_first_column
        if data.show_totals_row is not None:
            grid.show_totals_row = data.show_totals_row
        grid.updated_at = datetime.utcnow()
        await self.db.commit()
        await self.db.refresh(grid)
        org_id = await self._org_id(grid.app_id)
        await emit_event(
            db=self.db, org_id=org_id, event_category=EventCategory.ADMIN,
            event_type=EventType.DATA_GRID_UPDATED, actor_id=actor_id, app_id=grid.app_id,
            resource_type="data_grid", resource_id=grid.id,
            before=before, after={"name": grid.name},
        )
        return grid

    async def delete_grid(self, grid_id: str, actor_id: str | None) -> None:
        grid = await self.get_grid(grid_id)
        org_id = await self._org_id(grid.app_id)
        await self.db.delete(grid)
        await self.db.commit()
        await emit_event(
            db=self.db, org_id=org_id, event_category=EventCategory.ADMIN,
            event_type=EventType.DATA_GRID_DELETED, actor_id=actor_id, app_id=grid.app_id,
            resource_type="data_grid", resource_id=grid_id, before={"name": grid.name},
        )

    async def effective_view(
        self, grid: DataGrid, override_view_id: str | None = None,
    ) -> TableSavedView | None:
        """Pick which saved view the grid should render with.

        Priority: explicit override > grid.default_view_id > table is_default
        saved view > None.
        """
        if override_view_id:
            v = await self.db.get(TableSavedView, override_view_id)
            if v:
                return v
        if grid.default_view_id:
            v = await self.db.get(TableSavedView, grid.default_view_id)
            if v:
                return v
        # Table-level is_default, within this grid's own app: a shared table can
        # carry a default view per app, and a grid must fall back to its app's,
        # not a sibling's.
        row = (await self.db.execute(
            select(TableSavedView).where(
                TableSavedView.table_id == grid.table_id,
                TableSavedView.app_id == grid.app_id,
                TableSavedView.is_default == True,  # noqa: E712
            )
        )).scalars().first()
        return row

    async def _org_id(self, app_id: str) -> str:
        result = await self.db.execute(
            text("SELECT org_id FROM apps WHERE id = :id"), {"id": app_id},
        )
        row = result.fetchone()
        return row[0] if row else ""
