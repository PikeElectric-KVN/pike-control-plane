from __future__ import annotations
from typing import Optional
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.app_version import AppVersion


class AppVersionRepository:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def get_by_id(self, version_id: str) -> Optional[AppVersion]:
        result = await self.db.execute(select(AppVersion).where(AppVersion.id == version_id))
        return result.scalar_one_or_none()

    async def get_by_app_and_number(self, app_id: str, version_number: int) -> Optional[AppVersion]:
        result = await self.db.execute(
            select(AppVersion).where(
                AppVersion.app_id == app_id,
                AppVersion.version_number == version_number,
            )
        )
        return result.scalar_one_or_none()

    async def get_latest_version_number(self, app_id: str) -> int:
        result = await self.db.execute(
            select(func.max(AppVersion.version_number)).where(AppVersion.app_id == app_id)
        )
        max_version = result.scalar_one_or_none()
        return max_version or 0

    async def list_by_app(self, app_id: str, offset: int = 0, limit: int = 50) -> tuple[list[AppVersion], int]:
        count_result = await self.db.execute(
            select(func.count()).select_from(AppVersion).where(AppVersion.app_id == app_id)
        )
        total = count_result.scalar_one()
        result = await self.db.execute(
            select(AppVersion)
            .where(AppVersion.app_id == app_id)
            .order_by(AppVersion.version_number.desc())
            .offset(offset)
            .limit(limit)
        )
        return result.scalars().all(), total

    async def list(self, offset: int = 0, limit: int = 50) -> tuple[list[AppVersion], int]:
        count_result = await self.db.execute(select(func.count()).select_from(AppVersion))
        total = count_result.scalar_one()
        result = await self.db.execute(select(AppVersion).offset(offset).limit(limit))
        return result.scalars().all(), total

    async def create(self, **kwargs) -> AppVersion:
        version = AppVersion(**kwargs)
        self.db.add(version)
        await self.db.flush()
        await self.db.refresh(version)
        return version

    async def update(self, version: AppVersion, **kwargs) -> AppVersion:
        for key, value in kwargs.items():
            if value is not None:
                setattr(version, key, value)
        await self.db.flush()
        await self.db.refresh(version)
        return version

    async def delete(self, version: AppVersion) -> None:
        await self.db.delete(version)
        await self.db.flush()
