from __future__ import annotations
from typing import Optional
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm.attributes import flag_modified

from app.models.report import Report, Dashboard, Section


class ReportRepository:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def get_by_id(self, report_id: str) -> Optional[Report]:
        result = await self.db.execute(select(Report).where(Report.id == report_id))
        return result.scalar_one_or_none()

    async def list(self, offset: int = 0, limit: int = 50) -> tuple[list[Report], int]:
        count_result = await self.db.execute(select(func.count()).select_from(Report))
        total = count_result.scalar_one()
        result = await self.db.execute(select(Report).offset(offset).limit(limit))
        return result.scalars().all(), total

    async def list_by_app(self, app_id: str, offset: int = 0, limit: int = 50) -> tuple[list[Report], int]:
        count_result = await self.db.execute(
            select(func.count()).select_from(Report).where(Report.app_id == app_id)
        )
        total = count_result.scalar_one()
        result = await self.db.execute(
            select(Report).where(Report.app_id == app_id).offset(offset).limit(limit)
        )
        return result.scalars().all(), total

    async def create(self, **kwargs) -> Report:
        report = Report(**kwargs)
        self.db.add(report)
        await self.db.flush()
        await self.db.refresh(report)
        return report

    async def update(self, report: Report, **kwargs) -> Report:
        for key, value in kwargs.items():
            if value is not None:
                setattr(report, key, value)
                if isinstance(value, (dict, list)):
                    flag_modified(report, key)
        await self.db.flush()
        await self.db.refresh(report)
        return report

    async def delete(self, report: Report) -> None:
        await self.db.delete(report)
        await self.db.flush()


class DashboardRepository:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def get_by_id(self, dashboard_id: str) -> Optional[Dashboard]:
        result = await self.db.execute(select(Dashboard).where(Dashboard.id == dashboard_id))
        return result.scalar_one_or_none()

    async def list(self, offset: int = 0, limit: int = 50) -> tuple[list[Dashboard], int]:
        count_result = await self.db.execute(select(func.count()).select_from(Dashboard))
        total = count_result.scalar_one()
        result = await self.db.execute(select(Dashboard).offset(offset).limit(limit))
        return result.scalars().all(), total

    async def list_by_app(self, app_id: str, offset: int = 0, limit: int = 50) -> tuple[list[Dashboard], int]:
        count_result = await self.db.execute(
            select(func.count()).select_from(Dashboard).where(Dashboard.app_id == app_id)
        )
        total = count_result.scalar_one()
        result = await self.db.execute(
            select(Dashboard).where(Dashboard.app_id == app_id)
            .order_by(Dashboard.display_order, Dashboard.created_at)
            .offset(offset).limit(limit)
        )
        return result.scalars().all(), total

    async def create(self, **kwargs) -> Dashboard:
        dashboard = Dashboard(**kwargs)
        self.db.add(dashboard)
        await self.db.flush()
        await self.db.refresh(dashboard)
        return dashboard

    async def update(self, dashboard: Dashboard, **kwargs) -> Dashboard:
        for key, value in kwargs.items():
            if value is not None:
                setattr(dashboard, key, value)
                if isinstance(value, (dict, list)):
                    flag_modified(dashboard, key)
        await self.db.flush()
        await self.db.refresh(dashboard)
        return dashboard

    async def delete(self, dashboard: Dashboard) -> None:
        await self.db.delete(dashboard)
        await self.db.flush()


class SectionRepository:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def get_by_id(self, section_id: str) -> Optional[Section]:
        result = await self.db.execute(select(Section).where(Section.id == section_id))
        return result.scalar_one_or_none()

    async def list_by_app(self, app_id: str, offset: int = 0, limit: int = 50) -> tuple[list[Section], int]:
        count_result = await self.db.execute(
            select(func.count()).select_from(Section).where(Section.app_id == app_id)
        )
        total = count_result.scalar_one()
        result = await self.db.execute(
            select(Section).where(Section.app_id == app_id)
            .order_by(Section.display_order, Section.created_at)
            .offset(offset).limit(limit)
        )
        return result.scalars().all(), total

    async def create(self, **kwargs) -> Section:
        section = Section(**kwargs)
        self.db.add(section)
        await self.db.flush()
        await self.db.refresh(section)
        return section

    async def update(self, section: Section, **kwargs) -> Section:
        for key, value in kwargs.items():
            if value is not None:
                setattr(section, key, value)
                if isinstance(value, (dict, list)):
                    flag_modified(section, key)
        await self.db.flush()
        await self.db.refresh(section)
        return section

    async def delete(self, section: Section) -> None:
        await self.db.delete(section)
        await self.db.flush()
