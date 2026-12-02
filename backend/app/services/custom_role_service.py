from sqlalchemy.ext.asyncio import AsyncSession

from app.audit.emitter import emit_event
from app.audit.events import EventCategory, EventType
from app.core.errors import ForbiddenError, NotFoundError
from app.services.lookup_service import LookupService
from app.models.role import FieldPermission, PermissionGrant, Role, RowSecurityFilter
from app.repositories.role_repo import (
    FieldPermissionRepository,
    PermissionGrantRepository,
    RoleRepository,
    RowSecurityFilterRepository,
)
from app.services.permission_service import _BUILTIN_GRANTS
from app.schemas.role import (
    BatchFieldPermissionsRequest,
    BatchGrantsRequest,
    BatchRowFiltersRequest,
    CloneRoleRequest,
    PermissionGrantCreate,
    RoleCreate,
    RoleUpdate,
)


class CustomRoleService:
    def __init__(self, db: AsyncSession):
        self.db = db
        self.role_repo = RoleRepository(db)
        self.grant_repo = PermissionGrantRepository(db)
        self.fp_repo = FieldPermissionRepository(db)
        self.rsf_repo = RowSecurityFilterRepository(db)

    # ── Roles ─────────────────────────────────────────────────────────────────

    async def create_role(self, app_id: str, org_id: str, data: RoleCreate, actor_id: str) -> Role:
        role = await self.role_repo.create(
            app_id=app_id,
            name=data.name,
            description=data.description,
            is_builtin=data.is_builtin,
        )

        all_roles = await self.role_repo.list_by_app(app_id)
        await LookupService(self.db).rebuild_roles_lookup(app_id, all_roles)

        await emit_event(
            db=self.db,
            org_id=org_id,
            event_category=EventCategory.ADMIN,
            event_type=EventType.ROLE_CREATED,
            actor_id=actor_id,
            app_id=app_id,
            resource_type="role",
            resource_id=role.id,
            after={"name": role.name},
        )

        return role

    async def get_role(self, role_id: str) -> Role:
        role = await self.role_repo.get_by_id(role_id)
        if not role:
            raise NotFoundError(f"Role {role_id} not found")
        return role

    async def update_role(self, role_id: str, org_id: str, data: RoleUpdate, actor_id: str) -> Role:
        role = await self.get_role(role_id)
        before = {"name": role.name}
        updates = data.model_dump(exclude_none=True)
        updated = await self.role_repo.update(role, **updates)

        all_roles = await self.role_repo.list_by_app(role.app_id)
        await LookupService(self.db).rebuild_roles_lookup(role.app_id, all_roles)

        await emit_event(
            db=self.db,
            org_id=org_id,
            event_category=EventCategory.ADMIN,
            event_type=EventType.ROLE_UPDATED,
            actor_id=actor_id,
            app_id=role.app_id,
            resource_type="role",
            resource_id=role_id,
            before=before,
            after={"name": updated.name},
        )

        return updated

    async def delete_role(self, role_id: str, org_id: str | None = None, actor_id: str | None = None) -> None:
        role = await self.get_role(role_id)
        if role.is_builtin:
            raise ForbiddenError("Cannot delete a built-in role")

        if org_id and actor_id:
            await emit_event(
                db=self.db,
                org_id=org_id,
                event_category=EventCategory.ADMIN,
                event_type=EventType.ROLE_DELETED,
                actor_id=actor_id,
                app_id=role.app_id,
                resource_type="role",
                resource_id=role_id,
                before={"name": role.name},
            )

        app_id = role.app_id
        await self.role_repo.delete(role)

        remaining = await self.role_repo.list_by_app(app_id)
        await LookupService(self.db).rebuild_roles_lookup(app_id, remaining)

    async def list_roles_by_app(self, app_id: str) -> list[Role]:
        return await self.role_repo.list_by_app(app_id=app_id)

    async def clone_role(self, role_id: str, data: CloneRoleRequest, org_id: str, actor_id: str) -> Role:
        """Clone a role including all its grants and field permissions."""
        source = await self.get_role(role_id)

        new_role = await self.role_repo.create(
            app_id=source.app_id,
            name=data.name,
            description=data.description or f"Clone of {source.name}",
            is_builtin=False,
        )

        if source.is_builtin:
            for g in _BUILTIN_GRANTS.get(source.name, []):
                await self.grant_repo.create(
                    role_id=new_role.id,
                    resource_type=g["resource_type"],
                    resource_id=g.get("resource_id"),
                    action=g["action"],
                    allowed=g["allowed"],
                )
        else:
            for g in await self.grant_repo.list_by_role(role_id):
                await self.grant_repo.create(
                    role_id=new_role.id,
                    resource_type=g.resource_type,
                    resource_id=g.resource_id,
                    action=g.action,
                    allowed=g.allowed,
                )

        for fp in await self.fp_repo.list_by_role(role_id):
            await self.fp_repo.create(
                role_id=new_role.id,
                field_id=fp.field_id,
                is_hidden=fp.is_hidden,
                is_readonly=fp.is_readonly,
            )

        for rsf in await self.rsf_repo.list_by_role(role_id):
            await self.rsf_repo.create(
                role_id=new_role.id,
                table_id=rsf.table_id,
                filter_expr=rsf.filter_expr,
            )

        all_roles = await self.role_repo.list_by_app(source.app_id)
        await LookupService(self.db).rebuild_roles_lookup(source.app_id, all_roles)

        await emit_event(
            db=self.db,
            org_id=org_id,
            event_category=EventCategory.ADMIN,
            event_type=EventType.ROLE_CLONED,
            actor_id=actor_id,
            app_id=source.app_id,
            resource_type="role",
            resource_id=new_role.id,
            before={"source_role_id": role_id, "source_name": source.name},
            after={"name": new_role.name},
        )

        return new_role

    # ── Permission Grants ─────────────────────────────────────────────────────

    async def add_grant(self, role_id: str, data: PermissionGrantCreate) -> PermissionGrant:
        return await self.grant_repo.create(
            role_id=role_id,
            resource_type=data.resource_type,
            resource_id=data.resource_id,
            action=data.action,
            allowed=data.allowed,
        )

    async def list_grants(self, role_id: str) -> list[PermissionGrant]:
        return await self.grant_repo.list_by_role(role_id=role_id)

    async def delete_grant(self, grant_id: str) -> None:
        grant = await self.grant_repo.get_by_id(grant_id)
        if not grant:
            raise NotFoundError(f"Grant {grant_id} not found")
        await self.grant_repo.delete(grant)

    async def batch_set_grants(
        self, role_id: str, data: BatchGrantsRequest,
        org_id: str | None = None, actor_id: str | None = None,
    ) -> list[PermissionGrant]:
        """Replace all grants for a role atomically."""
        role = await self.get_role(role_id)
        if role.is_builtin:
            raise ForbiddenError("Cannot modify grants of a built-in role")

        old_grants = await self.grant_repo.list_by_role(role_id)
        before = [
            {"resource_type": g.resource_type, "resource_id": g.resource_id, "action": g.action, "allowed": g.allowed}
            for g in old_grants
        ]

        await self.grant_repo.delete_all_for_role(role_id)
        grants = []
        for g in data.grants:
            grant = await self.grant_repo.create(
                role_id=role_id,
                resource_type=g.resource_type,
                resource_id=g.resource_id,
                action=g.action,
                allowed=g.allowed,
            )
            grants.append(grant)

        if org_id and actor_id:
            after = [
                {"resource_type": g.resource_type, "resource_id": g.resource_id, "action": g.action, "allowed": g.allowed}
                for g in data.grants
            ]
            await emit_event(
                db=self.db,
                org_id=org_id,
                event_category=EventCategory.ADMIN,
                event_type=EventType.GRANTS_UPDATED,
                actor_id=actor_id,
                app_id=role.app_id,
                resource_type="role",
                resource_id=role_id,
                before={"grants": before},
                after={"grants": after},
            )

        return grants

    # ── Field Permissions ─────────────────────────────────────────────────────

    async def list_field_permissions(self, role_id: str) -> list[FieldPermission]:
        return await self.fp_repo.list_by_role(role_id)

    async def batch_set_field_permissions(
        self, role_id: str, data: BatchFieldPermissionsRequest,
        org_id: str | None = None, actor_id: str | None = None,
    ) -> list[FieldPermission]:
        """Replace all field permissions for a role atomically."""
        role = await self.get_role(role_id)
        old_fps = await self.fp_repo.list_by_role(role_id)
        before = [{"field_id": fp.field_id, "is_hidden": fp.is_hidden, "is_readonly": fp.is_readonly} for fp in old_fps]

        await self.fp_repo.delete_all_for_role(role_id)
        result = []
        for fp in data.permissions:
            created = await self.fp_repo.create(
                role_id=role_id,
                field_id=fp.field_id,
                is_hidden=fp.is_hidden,
                is_readonly=fp.is_readonly,
            )
            result.append(created)

        if org_id and actor_id:
            after = [{"field_id": fp.field_id, "is_hidden": fp.is_hidden, "is_readonly": fp.is_readonly} for fp in data.permissions]
            await emit_event(
                db=self.db,
                org_id=org_id,
                event_category=EventCategory.ADMIN,
                event_type=EventType.FIELD_PERMISSIONS_UPDATED,
                actor_id=actor_id,
                app_id=role.app_id,
                resource_type="role",
                resource_id=role_id,
                before={"field_permissions": before},
                after={"field_permissions": after},
            )

        return result

    # ── Row Security Filters ──────────────────────────────────────────────────

    async def list_row_filters(self, role_id: str) -> list[RowSecurityFilter]:
        return await self.rsf_repo.list_by_role(role_id)

    async def batch_set_row_filters(
        self, role_id: str, data: BatchRowFiltersRequest,
        org_id: str | None = None, actor_id: str | None = None,
    ) -> list[RowSecurityFilter]:
        """Replace all row security filters for a role atomically."""
        role = await self.get_role(role_id)
        old_rsfs = await self.rsf_repo.list_by_role(role_id)
        before = [{"table_id": rsf.table_id, "filter_expr": rsf.filter_expr} for rsf in old_rsfs]

        await self.rsf_repo.delete_all_for_role(role_id)
        result = []
        for f in data.filters:
            filter_expr = {
                "conditions": [c.model_dump() for c in f.conditions],
                "logic": f.logic,
            }
            created = await self.rsf_repo.create(
                role_id=role_id,
                table_id=f.table_id,
                filter_expr=filter_expr,
            )
            result.append(created)

        if org_id and actor_id:
            after = [{"table_id": f.table_id, "conditions": [c.model_dump() for c in f.conditions], "logic": f.logic} for f in data.filters]
            await emit_event(
                db=self.db,
                org_id=org_id,
                event_category=EventCategory.ADMIN,
                event_type=EventType.ROW_FILTERS_UPDATED,
                actor_id=actor_id,
                app_id=role.app_id,
                resource_type="role",
                resource_id=role_id,
                before={"row_filters": before},
                after={"row_filters": after},
            )

        return result
