from __future__ import annotations
from typing import Optional
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.relationship import TableRelationship


class RelationshipRepository:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def get_by_id(self, relationship_id: str) -> Optional[TableRelationship]:
        result = await self.db.execute(
            select(TableRelationship).where(TableRelationship.id == relationship_id)
        )
        return result.scalar_one_or_none()

    async def list(self, offset: int = 0, limit: int = 50) -> tuple[list[TableRelationship], int]:
        count_result = await self.db.execute(select(func.count()).select_from(TableRelationship))
        total = count_result.scalar_one()
        result = await self.db.execute(select(TableRelationship).offset(offset).limit(limit))
        return result.scalars().all(), total

    async def list_by_app(self, app_id: str) -> list[TableRelationship]:
        result = await self.db.execute(
            select(TableRelationship).where(TableRelationship.app_id == app_id)
        )
        return result.scalars().all()

    async def create(self, **kwargs) -> TableRelationship:
        relationship = TableRelationship(**kwargs)
        self.db.add(relationship)
        await self.db.flush()
        await self.db.refresh(relationship)
        return relationship

    async def update(self, relationship: TableRelationship, **kwargs) -> TableRelationship:
        for key, value in kwargs.items():
            if value is not None:
                setattr(relationship, key, value)
        await self.db.flush()
        await self.db.refresh(relationship)
        return relationship

    async def delete(self, relationship: TableRelationship) -> None:
        await self.db.delete(relationship)
        await self.db.flush()
