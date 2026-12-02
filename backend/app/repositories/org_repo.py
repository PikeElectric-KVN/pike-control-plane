from __future__ import annotations
from typing import Optional
from sqlalchemy import select, func
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.org import Org, OrgMembership


class OrgRepository:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def get_by_id(self, org_id: str) -> Optional[Org]:
        result = await self.db.execute(select(Org).where(Org.id == org_id))
        return result.scalar_one_or_none()

    async def get_by_slug(self, slug: str) -> Optional[Org]:
        result = await self.db.execute(select(Org).where(Org.slug == slug))
        return result.scalar_one_or_none()

    async def list(self, offset: int = 0, limit: int = 50) -> tuple[list[Org], int]:
        count_result = await self.db.execute(select(func.count()).select_from(Org))
        total = count_result.scalar_one()
        result = await self.db.execute(select(Org).offset(offset).limit(limit))
        return result.scalars().all(), total

    async def list_by_user(self, user_id: str, is_super_admin: bool = False, offset: int = 0, limit: int = 50) -> tuple[list[Org], int]:
        if is_super_admin:
            return await self.list(offset=offset, limit=limit)
        # Only orgs where the user has a direct org membership.
        # App-only members (invited to an app but not the org) access their apps
        # through direct links or the published portal, not the org switcher.
        org_ids_subq = select(OrgMembership.org_id).where(OrgMembership.user_id == user_id)
        count_result = await self.db.execute(select(func.count()).select_from(Org).where(Org.id.in_(org_ids_subq)))
        total = count_result.scalar_one()
        result = await self.db.execute(select(Org).where(Org.id.in_(org_ids_subq)).offset(offset).limit(limit))
        return result.scalars().all(), total

    async def create(self, **kwargs) -> Org:
        if not kwargs.get("shard_id"):
            # Place the org on a shard at creation rather than leaving it NULL.
            # NULL resolves to the default shard at runtime either way, but an
            # explicit value keeps "where does this org's data live" answerable
            # from the row alone, including after the default is changed.
            from app.db.routing import pick_shard_for_new_org
            kwargs["shard_id"] = await pick_shard_for_new_org(self.db)
        org = Org(**kwargs)
        self.db.add(org)
        await self.db.flush()
        await self.db.refresh(org)
        return org

    async def update(self, org: Org, **kwargs) -> Org:
        for key, value in kwargs.items():
            if value is not None:
                setattr(org, key, value)
        await self.db.flush()
        await self.db.refresh(org)
        return org

    async def delete(self, org: Org) -> None:
        await self.db.delete(org)
        await self.db.flush()


class OrgMembershipRepository:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def get_by_id(self, membership_id: str) -> Optional[OrgMembership]:
        result = await self.db.execute(select(OrgMembership).where(OrgMembership.id == membership_id))
        return result.scalar_one_or_none()

    async def get_by_org_and_user(self, org_id: str, user_id: str) -> Optional[OrgMembership]:
        result = await self.db.execute(
            select(OrgMembership).where(
                OrgMembership.org_id == org_id,
                OrgMembership.user_id == user_id,
            )
        )
        return result.scalar_one_or_none()

    async def list_by_org(self, org_id: str, offset: int = 0, limit: int = 50) -> tuple[list[OrgMembership], int]:
        count_result = await self.db.execute(
            select(func.count()).select_from(OrgMembership).where(OrgMembership.org_id == org_id)
        )
        total = count_result.scalar_one()
        result = await self.db.execute(
            select(OrgMembership).where(OrgMembership.org_id == org_id).offset(offset).limit(limit)
        )
        return result.scalars().all(), total

    async def list_by_user(self, user_id: str) -> list[OrgMembership]:
        result = await self.db.execute(
            select(OrgMembership).where(OrgMembership.user_id == user_id)
        )
        return result.scalars().all()

    async def create(self, **kwargs) -> OrgMembership:
        membership = OrgMembership(**kwargs)
        self.db.add(membership)
        await self.db.flush()
        await self.db.refresh(membership)
        return membership

    async def update(self, membership: OrgMembership, **kwargs) -> OrgMembership:
        for key, value in kwargs.items():
            if value is not None:
                setattr(membership, key, value)
        await self.db.flush()
        await self.db.refresh(membership)
        return membership

    async def delete(self, membership: OrgMembership) -> None:
        await self.db.delete(membership)
        await self.db.flush()
