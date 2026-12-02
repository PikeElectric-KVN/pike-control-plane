from typing import Optional
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.view import View


class ViewRepository:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def get_by_id(self, view_id: str) -> Optional[View]:
        result = await self.db.execute(select(View).where(View.id == view_id))
        return result.scalar_one_or_none()

    async def list_by_app(self, app_id: str) -> list[View]:
        result = await self.db.execute(
            select(View).where(View.app_id == app_id).order_by(View.name)
        )
        return list(result.scalars().all())

    async def create(self, **kwargs) -> View:
        view = View(**kwargs)
        self.db.add(view)
        await self.db.flush()
        await self.db.refresh(view)
        return view

    async def update(self, view: View, **kwargs) -> View:
        for key, value in kwargs.items():
            setattr(view, key, value)
        await self.db.flush()
        await self.db.refresh(view)
        return view

    async def delete(self, view: View) -> None:
        await self.db.delete(view)
        await self.db.flush()
