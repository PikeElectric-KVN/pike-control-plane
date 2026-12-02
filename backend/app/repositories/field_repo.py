from __future__ import annotations
from typing import Optional
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.field import Field


class FieldRepository:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def get_by_id(self, field_id: str) -> Optional[Field]:
        result = await self.db.execute(select(Field).where(Field.id == field_id))
        return result.scalar_one_or_none()

    async def list(self, offset: int = 0, limit: int = 50) -> tuple[list[Field], int]:
        count_result = await self.db.execute(select(func.count()).select_from(Field))
        total = count_result.scalar_one()
        result = await self.db.execute(select(Field).offset(offset).limit(limit))
        return result.scalars().all(), total

    async def list_by_table(self, table_id: str, offset: int = 0, limit: int = 500) -> tuple[list[Field], int]:
        count_result = await self.db.execute(
            select(func.count()).select_from(Field).where(Field.table_id == table_id)
        )
        total = count_result.scalar_one()
        result = await self.db.execute(
            select(Field)
            .where(Field.table_id == table_id)
            .order_by(Field.display_order)
            .offset(offset)
            .limit(limit)
        )
        return result.scalars().all(), total

    async def create(self, **kwargs) -> Field:
        field = Field(**kwargs)
        self.db.add(field)
        await self.db.flush()
        await self.db.refresh(field)
        return field

    async def update(self, field: Field, **kwargs) -> Field:
        for key, value in kwargs.items():
            if value is not None:
                setattr(field, key, value)
        await self.db.flush()
        await self.db.refresh(field)
        return field

    async def delete(self, field: Field) -> None:
        await self.db.delete(field)
        await self.db.flush()
