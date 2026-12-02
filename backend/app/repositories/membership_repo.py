from __future__ import annotations
from typing import Optional
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.app_membership import AppMembership
from app.models.app_invite import AppInvite
from app.models.org_invite import OrgInvite


class AppMembershipRepository:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def get_by_id(self, membership_id: str) -> Optional[AppMembership]:
        result = await self.db.execute(select(AppMembership).where(AppMembership.id == membership_id))
        return result.scalar_one_or_none()

    async def get_by_app_and_user(self, app_id: str, user_id: str) -> Optional[AppMembership]:
        result = await self.db.execute(
            select(AppMembership).where(
                AppMembership.app_id == app_id,
                AppMembership.user_id == user_id,
            )
        )
        return result.scalar_one_or_none()

    async def list(self, offset: int = 0, limit: int = 50) -> tuple[list[AppMembership], int]:
        count_result = await self.db.execute(select(func.count()).select_from(AppMembership))
        total = count_result.scalar_one()
        result = await self.db.execute(select(AppMembership).offset(offset).limit(limit))
        return result.scalars().all(), total

    async def list_by_app(self, app_id: str, offset: int = 0, limit: int = 50) -> tuple[list[AppMembership], int]:
        count_result = await self.db.execute(
            select(func.count()).select_from(AppMembership).where(AppMembership.app_id == app_id)
        )
        total = count_result.scalar_one()
        result = await self.db.execute(
            select(AppMembership).where(AppMembership.app_id == app_id).offset(offset).limit(limit)
        )
        return result.scalars().all(), total

    async def list_app_ids_by_user(self, user_id: str) -> list[str]:
        result = await self.db.execute(
            select(AppMembership.app_id).where(AppMembership.user_id == user_id)
        )
        return list(result.scalars().all())

    async def create(self, **kwargs) -> AppMembership:
        membership = AppMembership(**kwargs)
        self.db.add(membership)
        await self.db.flush()
        await self.db.refresh(membership)
        return membership

    async def update(self, membership: AppMembership, **kwargs) -> AppMembership:
        for key, value in kwargs.items():
            if value is not None:
                setattr(membership, key, value)
        await self.db.flush()
        await self.db.refresh(membership)
        return membership

    async def delete(self, membership: AppMembership) -> None:
        await self.db.delete(membership)
        await self.db.flush()


class AppInviteRepository:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def get_by_id(self, invite_id: str) -> Optional[AppInvite]:
        result = await self.db.execute(select(AppInvite).where(AppInvite.id == invite_id))
        return result.scalar_one_or_none()

    async def get_by_token(self, token: str) -> Optional[AppInvite]:
        result = await self.db.execute(select(AppInvite).where(AppInvite.token == token))
        return result.scalar_one_or_none()

    async def list_by_app(self, app_id: str, offset: int = 0, limit: int = 50, status: str | None = "pending") -> tuple[list[AppInvite], int]:
        where = [AppInvite.app_id == app_id]
        if status is not None:
            where.append(AppInvite.status == status)
        count_result = await self.db.execute(
            select(func.count()).select_from(AppInvite).where(*where)
        )
        total = count_result.scalar_one()
        result = await self.db.execute(
            select(AppInvite).where(*where).offset(offset).limit(limit)
        )
        return result.scalars().all(), total

    async def list(self, offset: int = 0, limit: int = 50) -> tuple[list[AppInvite], int]:
        count_result = await self.db.execute(select(func.count()).select_from(AppInvite))
        total = count_result.scalar_one()
        result = await self.db.execute(select(AppInvite).offset(offset).limit(limit))
        return result.scalars().all(), total

    async def create(self, **kwargs) -> AppInvite:
        invite = AppInvite(**kwargs)
        self.db.add(invite)
        await self.db.flush()
        await self.db.refresh(invite)
        return invite

    async def update(self, invite: AppInvite, **kwargs) -> AppInvite:
        for key, value in kwargs.items():
            if value is not None:
                setattr(invite, key, value)
        await self.db.flush()
        await self.db.refresh(invite)
        return invite

    async def delete(self, invite: AppInvite) -> None:
        await self.db.delete(invite)
        await self.db.flush()


class OrgInviteRepository:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def get_by_id(self, invite_id: str) -> Optional[OrgInvite]:
        result = await self.db.execute(select(OrgInvite).where(OrgInvite.id == invite_id))
        return result.scalar_one_or_none()

    async def get_by_token(self, token: str) -> Optional[OrgInvite]:
        result = await self.db.execute(select(OrgInvite).where(OrgInvite.token == token))
        return result.scalar_one_or_none()

    async def list_by_org(self, org_id: str, status: str | None = "pending", offset: int = 0, limit: int = 50) -> tuple[list[OrgInvite], int]:
        where = [OrgInvite.org_id == org_id]
        if status is not None:
            where.append(OrgInvite.status == status)
        count_result = await self.db.execute(
            select(func.count()).select_from(OrgInvite).where(*where)
        )
        total = count_result.scalar_one()
        result = await self.db.execute(
            select(OrgInvite).where(*where).order_by(OrgInvite.created_at.desc()).offset(offset).limit(limit)
        )
        return list(result.scalars().all()), total

    async def create(self, **kwargs) -> OrgInvite:
        invite = OrgInvite(**kwargs)
        self.db.add(invite)
        await self.db.flush()
        await self.db.refresh(invite)
        return invite

    async def update(self, invite: OrgInvite, **kwargs) -> OrgInvite:
        for key, value in kwargs.items():
            setattr(invite, key, value)
        await self.db.flush()
        return invite

    async def delete(self, invite: OrgInvite) -> None:
        await self.db.delete(invite)
        await self.db.flush()
