from __future__ import annotations
from typing import Optional
from sqlalchemy import select, func, delete
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.role import Role, PermissionGrant, FieldPermission, RowSecurityFilter


class RoleRepository:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def get_by_id(self, role_id: str) -> Optional[Role]:
        result = await self.db.execute(select(Role).where(Role.id == role_id))
        return result.scalar_one_or_none()

    async def list(self, offset: int = 0, limit: int = 50) -> tuple[list[Role], int]:
        count_result = await self.db.execute(select(func.count()).select_from(Role))
        total = count_result.scalar_one()
        result = await self.db.execute(select(Role).offset(offset).limit(limit))
        return result.scalars().all(), total

    async def list_by_app(self, app_id: str) -> list[Role]:
        result = await self.db.execute(select(Role).where(Role.app_id == app_id))
        return result.scalars().all()

    async def create(self, **kwargs) -> Role:
        role = Role(**kwargs)
        self.db.add(role)
        await self.db.flush()
        await self.db.refresh(role)
        return role

    async def update(self, role: Role, **kwargs) -> Role:
        for key, value in kwargs.items():
            if value is not None:
                setattr(role, key, value)
        await self.db.flush()
        await self.db.refresh(role)
        return role

    async def delete(self, role: Role) -> None:
        await self.db.delete(role)
        await self.db.flush()


class PermissionGrantRepository:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def get_by_id(self, grant_id: str) -> Optional[PermissionGrant]:
        result = await self.db.execute(select(PermissionGrant).where(PermissionGrant.id == grant_id))
        return result.scalar_one_or_none()

    async def list_by_role(self, role_id: str) -> list[PermissionGrant]:
        result = await self.db.execute(select(PermissionGrant).where(PermissionGrant.role_id == role_id))
        return result.scalars().all()

    async def list(self, offset: int = 0, limit: int = 50) -> tuple[list[PermissionGrant], int]:
        count_result = await self.db.execute(select(func.count()).select_from(PermissionGrant))
        total = count_result.scalar_one()
        result = await self.db.execute(select(PermissionGrant).offset(offset).limit(limit))
        return result.scalars().all(), total

    async def create(self, **kwargs) -> PermissionGrant:
        grant = PermissionGrant(**kwargs)
        self.db.add(grant)
        await self.db.flush()
        await self.db.refresh(grant)
        return grant

    async def update(self, grant: PermissionGrant, **kwargs) -> PermissionGrant:
        for key, value in kwargs.items():
            if value is not None:
                setattr(grant, key, value)
        await self.db.flush()
        await self.db.refresh(grant)
        return grant

    async def delete(self, grant: PermissionGrant) -> None:
        await self.db.delete(grant)
        await self.db.flush()

    async def delete_all_for_role(self, role_id: str) -> None:
        await self.db.execute(delete(PermissionGrant).where(PermissionGrant.role_id == role_id))
        await self.db.flush()


class FieldPermissionRepository:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def list_by_role(self, role_id: str) -> list[FieldPermission]:
        result = await self.db.execute(select(FieldPermission).where(FieldPermission.role_id == role_id))
        return result.scalars().all()

    async def list_by_role_and_table_fields(self, role_id: str, field_ids: list[str]) -> list[FieldPermission]:
        result = await self.db.execute(
            select(FieldPermission).where(
                FieldPermission.role_id == role_id,
                FieldPermission.field_id.in_(field_ids),
            )
        )
        return result.scalars().all()

    async def create(self, **kwargs) -> FieldPermission:
        fp = FieldPermission(**kwargs)
        self.db.add(fp)
        await self.db.flush()
        await self.db.refresh(fp)
        return fp

    async def delete(self, fp: FieldPermission) -> None:
        await self.db.delete(fp)
        await self.db.flush()

    async def delete_all_for_role(self, role_id: str) -> None:
        await self.db.execute(delete(FieldPermission).where(FieldPermission.role_id == role_id))
        await self.db.flush()


class RowSecurityFilterRepository:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def list_by_role(self, role_id: str) -> list[RowSecurityFilter]:
        result = await self.db.execute(select(RowSecurityFilter).where(RowSecurityFilter.role_id == role_id))
        return result.scalars().all()

    async def get_by_role_and_table(self, role_id: str, table_id: str) -> Optional[RowSecurityFilter]:
        result = await self.db.execute(
            select(RowSecurityFilter).where(
                RowSecurityFilter.role_id == role_id,
                RowSecurityFilter.table_id == table_id,
            )
        )
        return result.scalar_one_or_none()

    async def create(self, **kwargs) -> RowSecurityFilter:
        rsf = RowSecurityFilter(**kwargs)
        self.db.add(rsf)
        await self.db.flush()
        await self.db.refresh(rsf)
        return rsf

    async def delete(self, rsf: RowSecurityFilter) -> None:
        await self.db.delete(rsf)
        await self.db.flush()

    async def delete_all_for_role(self, role_id: str) -> None:
        await self.db.execute(delete(RowSecurityFilter).where(RowSecurityFilter.role_id == role_id))
        await self.db.flush()
