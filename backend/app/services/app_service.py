from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit.emitter import emit_event
from app.audit.events import EventCategory, EventType
from app.core.errors import NotFoundError, PikeException
from app.models.app import App
from app.repositories.app_repo import AppRepository
from app.repositories.membership_repo import AppMembershipRepository
from app.repositories.role_repo import RoleRepository
from app.repositories.table_repo import TableRepository
from app.schemas.app import AppCreate, AppUpdate
from app.services.blob_cleanup_service import enqueue_app_blob_deletions
from app.services.org_service import OrgService

# Default built-in roles seeded for every new app.
# Descriptions mirror what CLAUDE.md defines for each role.
_BUILTIN_ROLES = [
    {
        "name": "Admin",
        "description": "Full access — schema changes, publish, manage members, configure roles and workflows.",
    },
    {
        "name": "Contributor",
        "description": "View + create/edit/delete records, submit forms. Cannot modify app schema or settings.",
    },
    {
        "name": "Viewer",
        "description": "Read records, view reports and dashboards. Cannot create, edit, or delete anything.",
    },
]


class AppService:
    def __init__(self, db: AsyncSession):
        self.db = db
        self.app_repo = AppRepository(db)
        self.table_repo = TableRepository(db)

    async def create_app(self, org_id: str, data: AppCreate, creator_user_id: str) -> App:
        # ── App-name dedup (per-org, case-insensitive) ────────────────────────
        # Apps are org-scoped, so two orgs can have apps with the same name.
        # Within an org, treat case-different names as the same to avoid the
        # "Customers" / "customers" double-row confusion. Existing duplicate
        # rows in legacy data remain valid — this check only fires on new
        # creates.
        trimmed_name = (data.name or "").strip()
        if not trimmed_name:
            raise PikeException(
                code="APP_NAME_REQUIRED",
                message="App name is required.",
                status_code=400,
            )
        dup = (await self.db.execute(
            select(App.id).where(
                App.org_id == org_id,
                func.lower(App.name) == trimmed_name.lower(),
            ).limit(1)
        )).scalar_one_or_none()
        if dup:
            raise PikeException(
                code="APP_NAME_DUPLICATE",
                message="An app with this name already exists in this organization.",
                status_code=409,
            )

        # Apps no longer own a Postgres schema — every app in the org writes its
        # physical tables into the org's shared schema (e.g. `org_acme_a1b2c3.customers`).
        # Make sure it exists before the first table can be created.
        await OrgService(self.db).ensure_org_schema(org_id)

        app = await self.app_repo.create(
            org_id=org_id,
            name=trimmed_name,
            description=data.description,
            status="draft",
            created_by=creator_user_id,
        )

        # ── Seed built-in roles ───────────────────────────────────────────────
        role_repo = RoleRepository(self.db)
        admin_role = None
        seeded_roles = []
        for role_def in _BUILTIN_ROLES:
            role = await role_repo.create(
                app_id=app.id,
                name=role_def["name"],
                description=role_def["description"],
                is_builtin=True,
            )
            seeded_roles.append(role)
            if role_def["name"] == "Admin":
                admin_role = role

        # ── Add creator as Admin member ───────────────────────────────────────
        if admin_role:
            membership_repo = AppMembershipRepository(self.db)
            await membership_repo.create(
                app_id=app.id,
                user_id=creator_user_id,
                role_id=admin_role.id,
            )

        # ── Seed system Roles lookup ──────────────────────────────────────────
        from app.services.lookup_service import LookupService
        await LookupService(self.db).rebuild_roles_lookup(app.id, seeded_roles)

        await emit_event(
            db=self.db,
            org_id=org_id,
            event_category=EventCategory.ADMIN,
            event_type="APP_CREATED",
            actor_id=creator_user_id,
            app_id=app.id,
            resource_type="app",
            resource_id=app.id,
            after={"name": app.name},
        )

        return app

    async def get_app(self, app_id: str) -> App:
        app = await self.app_repo.get_by_id(app_id)
        if not app:
            raise NotFoundError(f"App {app_id} not found")
        return app

    async def get_app_with_tables(self, app_id: str) -> dict:
        app = await self.get_app(app_id)
        # Every table the app can reach, which is every table in its org.
        tables, _ = await self.table_repo.list_visible_to_app(app_id, limit=500)
        return {"app": app, "tables": tables}

    async def update_app(self, app_id: str, data: AppUpdate, actor_id: str) -> App:
        app = await self.get_app(app_id)
        updates = data.model_dump(exclude_none=True)

        before = {"name": app.name, "description": app.description, "status": app.status}
        updated = await self.app_repo.update(app, **updates)
        after = {"name": updated.name, "description": updated.description, "status": updated.status}

        await emit_event(
            db=self.db,
            org_id=app.org_id,
            event_category=EventCategory.ADMIN,
            event_type="APP_UPDATED",
            actor_id=actor_id,
            app_id=app_id,
            resource_type="app",
            resource_id=app_id,
            before=before,
            after=after,
        )

        return updated

    async def delete_app(self, app_id: str, actor_id: str) -> None:
        app = await self.get_app(app_id)

        # Deliberately drops NO tables. Tables belong to the org, not to an app
        # (see `app.models.table`), so deleting an app removes the app and the
        # things that are genuinely its own — forms, grids, roles, workflows —
        # and leaves the data behind for whatever else in the org reads it.
        #
        # This used to drop every table whose `owner_app_id` matched, which
        # destroyed data a sibling app was still using: nothing recorded that the
        # other app depended on the table, so "owned by the app being deleted"
        # was read as "safe to drop". Removing an app must never be a data
        # deletion. A table is removed only by deleting the table itself
        # (`TableService.delete_table`), where that is the stated intent.

        await emit_event(
            db=self.db,
            org_id=app.org_id,
            event_category=EventCategory.ADMIN,
            event_type="APP_DELETED",
            actor_id=actor_id,
            app_id=app_id,
            resource_type="app",
            resource_id=app_id,
            before={"name": app.name},
        )

        # Queue every blob stored under this app BEFORE the row delete: the
        # cascade removes the azure_blob integration the sweeper would need to
        # resolve their container, and the sweep below removes the attachment
        # rows this statement reads. Queue rows have no FK, so they survive.
        # `attachments` + `blob_deletion_queue` are on the org's shard;
        # `app_integrations` is control-plane.
        from app.db.routing import data_db
        await enqueue_app_blob_deletions(
            await data_db(self.db, app.org_id), app_id, control_db=self.db
        )

        # The cascade below stops at the control plane. Attachments and record
        # comments live on the org's shard, where Postgres cannot see the app
        # row at all, so their cleanup is scheduled explicitly here — while the
        # `tables` rows still exist to enumerate. It runs after this
        # transaction commits. See app/services/data_plane_sweeper.py.
        from app.services.data_plane_sweeper import DataPlaneSweeper
        await DataPlaneSweeper(self.db).schedule_app(app.org_id, app_id)

        # Delete app row — FK CASCADE removes forms, reports, workflows,
        # memberships, invites, versions and this app's audit events. NOT
        # tables: they hang off `orgs`, so they and their fields and data stay.
        await self.app_repo.delete(app)

    async def list_apps_by_org(self, org_id: str, offset: int = 0, limit: int = 50) -> tuple[list[App], int]:
        return await self.app_repo.list_by_org(org_id=org_id, offset=offset, limit=limit)

    async def list_apps_for_user(self, org_id: str, user_id: str, offset: int = 0, limit: int = 50) -> tuple[list[App], int]:
        from sqlalchemy import select, func
        from app.repositories.membership_repo import AppMembershipRepository
        membership_repo = AppMembershipRepository(self.db)
        app_ids = await membership_repo.list_app_ids_by_user(user_id)
        count_result = await self.db.execute(
            select(func.count()).select_from(App).where(App.org_id == org_id, App.id.in_(app_ids))
        )
        total = count_result.scalar_one()
        result = await self.db.execute(
            select(App).where(App.org_id == org_id, App.id.in_(app_ids)).offset(offset).limit(limit)
        )
        return result.scalars().all(), total
