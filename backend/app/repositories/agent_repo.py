from __future__ import annotations
from typing import Optional
from sqlalchemy import or_, select, func, delete
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.agent import Agent
from app.models.agent_tool import AgentTool
from app.models.tool import Tool


class AgentRepository:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def get_by_id(self, agent_id: str) -> Optional[Agent]:
        result = await self.db.execute(select(Agent).where(Agent.id == agent_id))
        return result.scalar_one_or_none()

    async def list_by_app(self, app_id: str, offset: int = 0, limit: int = 50) -> tuple[list[Agent], int]:
        """Return user-defined agents for this app UNION platform system agents.

        System agents (`app_id IS NULL AND is_system = true`) are visible from
        every app — they're built-in tools the platform provides everywhere.
        """
        scope = or_(Agent.app_id == app_id, Agent.is_system.is_(True))
        count_result = await self.db.execute(
            select(func.count()).select_from(Agent).where(scope)
        )
        total = count_result.scalar_one()
        result = await self.db.execute(
            # User-created agents first so an app's own agents aren't buried
            # under platform system agents; system agents listed after.
            select(Agent).where(scope)
            .order_by(Agent.is_system.asc(), Agent.created_at)
            .offset(offset).limit(limit)
        )
        return list(result.scalars().all()), total

    async def create(self, **kwargs) -> Agent:
        agent = Agent(**kwargs)
        self.db.add(agent)
        await self.db.flush()
        await self.db.refresh(agent)
        return agent

    async def update(self, agent: Agent, **kwargs) -> Agent:
        for key, value in kwargs.items():
            setattr(agent, key, value)
        await self.db.flush()
        await self.db.refresh(agent)
        return agent

    async def delete(self, agent: Agent) -> None:
        await self.db.delete(agent)
        await self.db.flush()

    async def get_tools(self, agent_id: str) -> list[Tool]:
        """Return tools attached to an agent in their stable sort order."""
        stmt = (
            select(Tool)
            .join(AgentTool, AgentTool.tool_id == Tool.id)
            .where(AgentTool.agent_id == agent_id)
            .order_by(AgentTool.sort_order, Tool.name)
        )
        result = await self.db.execute(stmt)
        return list(result.scalars().all())

    async def set_tools(self, agent_id: str, tool_ids: list[str]) -> None:
        """Replace the agent's tool set in one transaction."""
        await self.db.execute(delete(AgentTool).where(AgentTool.agent_id == agent_id))
        for idx, tid in enumerate(tool_ids):
            self.db.add(AgentTool(agent_id=agent_id, tool_id=tid, sort_order=idx))
        await self.db.flush()
