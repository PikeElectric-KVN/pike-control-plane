from __future__ import annotations
from typing import Optional
from sqlalchemy import or_, select, func
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.tool import Tool


class ToolRepository:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def get_by_id(self, tool_id: str) -> Optional[Tool]:
        result = await self.db.execute(select(Tool).where(Tool.id == tool_id))
        return result.scalar_one_or_none()

    async def list_by_app(self, app_id: str, offset: int = 0, limit: int = 50) -> tuple[list[Tool], int]:
        """Return user-defined tools for this app UNION platform system tools.

        System tools (`app_id IS NULL AND is_system = true`) are visible from
        every app and can be attached to any agent.
        """
        scope = or_(Tool.app_id == app_id, Tool.is_system.is_(True))
        count_result = await self.db.execute(
            select(func.count()).select_from(Tool).where(scope)
        )
        total = count_result.scalar_one()
        result = await self.db.execute(
            select(Tool).where(scope)
            # User-created tools first so an app's own tools aren't buried under
            # the 60+ platform system tools; system tools listed after.
            .order_by(Tool.is_system.asc(), Tool.created_at)
            .offset(offset).limit(limit)
        )
        return list(result.scalars().all()), total

    async def list_by_ids(self, tool_ids: list[str]) -> list[Tool]:
        if not tool_ids:
            return []
        result = await self.db.execute(select(Tool).where(Tool.id.in_(tool_ids)))
        return list(result.scalars().all())

    async def create(self, **kwargs) -> Tool:
        tool = Tool(**kwargs)
        self.db.add(tool)
        await self.db.flush()
        await self.db.refresh(tool)
        return tool

    async def update(self, tool: Tool, **kwargs) -> Tool:
        for key, value in kwargs.items():
            setattr(tool, key, value)
        await self.db.flush()
        await self.db.refresh(tool)
        return tool

    async def delete(self, tool: Tool) -> None:
        await self.db.delete(tool)
        await self.db.flush()
