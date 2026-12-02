from __future__ import annotations
from typing import Optional
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.app import App
from app.models.table import Table


class TableRepository:
    def __init__(self, db: AsyncSession):
        self.db = db

    def _org_of_app(self, app_id: str):
        """Scalar subquery for an app's org_id.

        Table visibility is org-wide: every app in an org shares one Postgres
        schema, so any app may reference any table in its org. There is no
        per-app opt-in link (`app_tables` is gone). Authorization is still
        per-app and unaffected — see PermissionService, which gates read/write
        on (user, app) roles and field/row rules, never on table visibility.
        """
        return select(App.org_id).where(App.id == app_id).scalar_subquery()

    async def get_by_id(self, table_id: str) -> Optional[Table]:
        result = await self.db.execute(select(Table).where(Table.id == table_id))
        return result.scalar_one_or_none()

    async def get_by_physical_name(self, physical_name: str) -> Optional[Table]:
        result = await self.db.execute(select(Table).where(Table.physical_table_name == physical_name))
        return result.scalar_one_or_none()

    async def list(self, offset: int = 0, limit: int = 50) -> tuple[list[Table], int]:
        count_result = await self.db.execute(select(func.count()).select_from(Table))
        total = count_result.scalar_one()
        result = await self.db.execute(select(Table).offset(offset).limit(limit))
        return result.scalars().all(), total

    async def list_accessible_by_app(self, app_id: str) -> list[Table]:
        """Every table this app may reference — i.e. every table in its org."""
        result = await self.db.execute(
            select(Table).where(Table.org_id == self._org_of_app(app_id))
        )
        return result.scalars().all()

    async def is_accessible_by_app(self, app_id: str, table_id: str) -> bool:
        """Whether this app may reference the table — i.e. same org.

        The membership test behind `list_accessible_by_app`, for the call sites
        that hold a single table id (data grids, workflow actions, Builder AI).
        Authorization is separate and still per-app — see `PermissionService`.
        """
        result = await self.db.execute(
            select(func.count())
            .select_from(Table)
            .where(Table.id == table_id, Table.org_id == self._org_of_app(app_id))
        )
        return result.scalar_one() > 0

    async def list_visible_to_app(
        self, app_id: str | None, offset: int = 0, limit: int = 50, *, org_id: str | None = None,
    ) -> tuple[list[Table], int]:
        """Paginated org-wide visibility — what the Tables screen and the table
        pickers show, ordered by name.

        There is no "owned first" tier any more: tables have no owning app, so
        every table in the org is equally this app's to use. (The old
        `list_by_app` companion, which returned only owned tables and backed
        `delete_app`, is gone with it — deleting an app no longer deletes data.)
        """
        # `org_id` alone when acting as the org with no app (see ActingApp).
        scope = Table.org_id == (org_id if org_id else self._org_of_app(app_id))
        total = (await self.db.execute(
            select(func.count()).select_from(Table).where(scope)
        )).scalar_one()
        result = await self.db.execute(
            select(Table)
            .where(scope)
            .order_by(Table.name)
            .offset(offset)
            .limit(limit)
        )
        return result.scalars().all(), total

    async def create(self, **kwargs) -> Table:
        table = Table(**kwargs)
        self.db.add(table)
        await self.db.flush()
        await self.db.refresh(table)
        return table

    async def update(self, table: Table, **kwargs) -> Table:
        for key, value in kwargs.items():
            if value is not None:
                setattr(table, key, value)
        await self.db.flush()
        await self.db.refresh(table)
        return table

    async def delete(self, table: Table) -> None:
        await self.db.delete(table)
        await self.db.flush()
