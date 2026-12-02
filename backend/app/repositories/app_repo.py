from __future__ import annotations
from typing import Optional
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import flag_modified

from app.models.app import App


class AppRepository:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def get_by_id(self, app_id: str) -> Optional[App]:
        result = await self.db.execute(select(App).where(App.id == app_id))
        return result.scalar_one_or_none()

    async def list(self, offset: int = 0, limit: int = 50) -> tuple[list[App], int]:
        count_result = await self.db.execute(select(func.count()).select_from(App))
        total = count_result.scalar_one()
        result = await self.db.execute(select(App).offset(offset).limit(limit))
        return result.scalars().all(), total

    async def list_by_org(self, org_id: str, offset: int = 0, limit: int = 50) -> tuple[list[App], int]:
        count_result = await self.db.execute(
            select(func.count()).select_from(App).where(App.org_id == org_id)
        )
        total = count_result.scalar_one()
        result = await self.db.execute(
            select(App).where(App.org_id == org_id).offset(offset).limit(limit)
        )
        return result.scalars().all(), total

    async def create(self, **kwargs) -> App:
        app = App(**kwargs)
        self.db.add(app)
        await self.db.flush()
        await self.db.refresh(app)
        return app

    async def update(self, app: App, **kwargs) -> App:
        for key, value in kwargs.items():
            if value is not None:
                setattr(app, key, value)
                if isinstance(value, dict):
                    flag_modified(app, key)
        await self.db.flush()
        await self.db.refresh(app)
        return app

    async def delete(self, app: App) -> None:
        await self.db.delete(app)
        await self.db.flush()
