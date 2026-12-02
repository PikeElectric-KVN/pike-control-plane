import uuid
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ConflictError, NotFoundError
from app.models.org import Org, OrgMembership
from app.repositories.org_repo import OrgRepository, OrgMembershipRepository
from app.schemas.org import OrgCreate, OrgUpdate
from app.services._naming import org_schema_name
from app.services.provisioning_service import ProvisioningService


class OrgService:
    def __init__(self, db: AsyncSession):
        self.db = db
        self.org_repo = OrgRepository(db)
        self.membership_repo = OrgMembershipRepository(db)

    async def ensure_org_schema(self, org_id: str) -> str:
        """Return the org's Postgres schema, provisioning it on first use.

        Every physical table for every app in this org lives here. The name is
        derived from the slug + id once and then frozen in `orgs.db_schema` —
        renaming the org (or its slug) never renames the schema, same contract
        as `tables.physical_table_name`.

        Idempotent, and safe to call from any path that is about to create a
        physical table (app create, table create, app import), which covers
        orgs seeded by fixtures or created before this column existed.
        """
        org = await self.get_org(org_id)
        if org.db_schema:
            return org.db_schema
        schema = org_schema_name(org.slug, org.id)
        # org_id explicitly: `db_schema` is written on the next line, so schema
        # -> org routing cannot resolve this one yet.
        await ProvisioningService(self.db).create_schema(schema, org_id=org.id)
        await self.org_repo.update(org, db_schema=schema)
        return schema

    async def create_org(self, data: OrgCreate, creator_user_id: str, creator_is_super_admin: bool = False) -> Org:
        existing = await self.org_repo.get_by_slug(data.slug)
        if existing:
            raise ConflictError(f"Org with slug '{data.slug}' already exists")

        org = await self.org_repo.create(name=data.name, slug=data.slug)

        # Provision the org's dedicated Postgres schema. Done here (rather than
        # lazily on first app) so a brand-new org is immediately usable and the
        # schema name is visible in org settings straight away.
        await self.ensure_org_schema(org.id)

        # Super admins have implicit admin access to all orgs — don't add them as explicit members.
        if not creator_is_super_admin:
            await self.membership_repo.create(
                org_id=org.id,
                user_id=creator_user_id,
                role="owner",
            )

        return org

    async def get_org(self, org_id: str) -> Org:
        org = await self.org_repo.get_by_id(org_id)
        if not org:
            raise NotFoundError(f"Org {org_id} not found")
        return org

    async def update_org(self, org_id: str, data: OrgUpdate) -> Org:
        org = await self.get_org(org_id)
        updates = data.model_dump(exclude_none=True)
        if "slug" in updates:
            existing = await self.org_repo.get_by_slug(updates["slug"])
            if existing and existing.id != org_id:
                raise ConflictError(f"Org with slug '{updates['slug']}' already exists")
        return await self.org_repo.update(org, **updates)

    async def list_orgs(self, user_id: str, is_super_admin: bool = False, offset: int = 0, limit: int = 50) -> tuple[list[Org], int]:
        return await self.org_repo.list_by_user(user_id=user_id, is_super_admin=is_super_admin, offset=offset, limit=limit)

    async def add_member(self, org_id: str, user_id: str, role: str) -> OrgMembership:
        existing = await self.membership_repo.get_by_org_and_user(org_id, user_id)
        if existing:
            raise ConflictError(f"User {user_id} is already a member of org {org_id}")
        return await self.membership_repo.create(org_id=org_id, user_id=user_id, role=role)
