from typing import Optional
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.lookup import Lookup


class LookupRepository:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def list_by_app(self, app_id: str) -> list[Lookup]:
        result = await self.db.execute(
            select(Lookup).where(Lookup.app_id == app_id).order_by(Lookup.name)
        )
        return list(result.scalars().all())

    async def list_for_app(self, app_id: str) -> list[Lookup]:
        """Every lookup list an app can use: all of its org's lists, except
        other apps' system lists (each app has its own "Roles")."""
        from sqlalchemy import and_, or_
        from app.models.app import App

        org_id = select(App.org_id).where(App.id == app_id).scalar_subquery()
        result = await self.db.execute(
            select(Lookup)
            .where(
                or_(Lookup.org_id == org_id, Lookup.app_id == app_id),
                or_(
                    Lookup.app_id == app_id,
                    Lookup.description.is_(None),
                    ~Lookup.description.like("__system:%"),
                ),
            )
            .order_by(Lookup.name)
        )
        return list(result.scalars().all())

    async def get(self, lookup_id: str) -> Optional[Lookup]:
        result = await self.db.execute(select(Lookup).where(Lookup.id == lookup_id))
        return result.scalar_one_or_none()

    async def create(self, **kwargs) -> Lookup:
        lookup = Lookup(**kwargs)
        self.db.add(lookup)
        await self.db.flush()
        await self.db.refresh(lookup)
        return lookup

    async def update(self, lookup: Lookup, **kwargs) -> Lookup:
        for key, value in kwargs.items():
            setattr(lookup, key, value)
        await self.db.flush()
        await self.db.refresh(lookup)
        return lookup

    async def delete(self, lookup: Lookup) -> None:
        await self.db.delete(lookup)
        await self.db.flush()
