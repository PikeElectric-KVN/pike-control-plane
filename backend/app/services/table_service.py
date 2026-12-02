from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit.emitter import emit_event
from app.audit.events import EventCategory, EventType
from app.core.errors import ConflictError, NotFoundError, ValidationError
from app.models.field import Field
from app.models.table import Table
from app.repositories.table_repo import TableRepository
from app.repositories.field_repo import FieldRepository
from app.schemas.table import TableCreate, TableUpdate
from app.services._naming import slugify, unique_table_name
from app.services.org_service import OrgService
from app.services.provisioning_service import ProvisioningService


# Canonical system fields seeded for every user-defined table. Kept in sync
# with the columns that `ProvisioningService.create_physical_table` actually
# creates, so the metadata layer always mirrors the physical schema.
# created_by / updated_by store a user id in a plain VARCHAR(36) column — their
# stored type is `text` (a real Postgres type), not the `user` presentation
# type. The "User (Org Member)" rendering (member name/avatar) is applied by
# the datagrid / form / table surfaces, not by the column's stored type.
_SYSTEM_FIELD_DEFS = [
    {"name": "id",         "field_type": "uuid",     "display_order": 0, "is_primary_key": True,  "is_required": True,  "is_unique": True},
    {"name": "created_by", "field_type": "text",     "display_order": 1, "is_primary_key": False, "is_required": False, "is_unique": False},
    {"name": "created_on", "field_type": "datetime", "display_order": 2, "is_primary_key": False, "is_required": False, "is_unique": False},
    {"name": "updated_by", "field_type": "text",     "display_order": 3, "is_primary_key": False, "is_required": False, "is_unique": False},
    {"name": "updated_on", "field_type": "datetime", "display_order": 4, "is_primary_key": False, "is_required": False, "is_unique": False},
]


class TableService:
    def __init__(self, db: AsyncSession, acting_app_id: str | None = None):
        self.db = db
        self.table_repo = TableRepository(db)
        self.field_repo = FieldRepository(db)
        self.provisioning = ProvisioningService(db)
        # Audit attribution only — see `FieldService.__init__`. A table belongs
        # to an org, so it cannot name the app a schema change was made from.
        self.acting_app_id = acting_app_id

    async def create_table(self, app_id: str | None, org_id: str, data: TableCreate, actor_id: str) -> Table:
        import uuid
        table_id = str(uuid.uuid4())

        # Reject duplicate names within the ORG, not just the app. Tables are
        # visible org-wide, and pickers, workflow `query_table()` and Builder AI
        # all resolve them by name — two "Customers" in one org would be
        # ambiguous wherever a name is the only identifier the caller has.
        existing_names = (await self.db.execute(
            select(Table.name).where(Table.org_id == org_id)
        )).scalars().all()
        if data.name.strip().lower() in {n.strip().lower() for n in existing_names}:
            raise ConflictError(
                f"A table named '{data.name}' already exists in this organization. "
                "Tables are shared across every app in the org, so names must be unique."
            )

        # Physical tables go in the ORG's schema, shared by every app in the org,
        # as a human-readable name (e.g. `org_acme_a1b2c3.customers`).
        schema = await OrgService(self.db).ensure_org_schema(org_id)
        base = slugify(data.name, fallback="table")
        # Dedup against every table already in this schema — i.e. the whole org,
        # not just this app. Two apps that each create "Customers" get
        # `customers` and `customers_2`; to *share* one physical table, both
        # apps just reference it (every org table is visible org-wide) rather
        # than issuing a second CREATE TABLE.
        existing_rows = (await self.db.execute(
            select(Table.physical_table_name).where(Table.org_id == org_id)
        )).all()
        existing_bases = {
            row[0].split(".", 1)[1] if "." in row[0] else row[0]
            for row in existing_rows if row[0]
        }
        base = unique_table_name(base, existing_bases)
        physical_name = f"{schema}.{base}"

        # `app_id` is kept as a parameter for audit attribution below — it says
        # which app the table was created FROM. It is not stored on the table:
        # the new table is an org asset, equally available to every app in it.
        table = await self.table_repo.create(
            id=table_id,
            org_id=org_id,
            name=data.name,
            display_name=data.display_name,
            description=data.description,
            physical_table_name=physical_name,
        )

        await self.provisioning.create_physical_table(physical_name)

        # Seed system fields: id (PK) + audit columns
        for sf in _SYSTEM_FIELD_DEFS:
            await self.field_repo.create(
                table_id=table.id,
                is_system=True,
                is_indexed=False,
                **sf,
            )

        await emit_event(
            db=self.db,
            org_id=org_id,
            event_category=EventCategory.SCHEMA,
            event_type=EventType.TABLE_CREATED,
            actor_id=actor_id,
            app_id=app_id,
            resource_type="table",
            resource_id=table.id,
            after={"name": table.name, "physical_table_name": physical_name},
        )

        return table

    async def get_table(self, table_id: str) -> Table:
        table = await self.table_repo.get_by_id(table_id)
        if not table:
            raise NotFoundError(f"Table {table_id} not found")
        await self._ensure_system_fields(table_id)
        return table

    async def _ensure_system_fields(self, table_id: str) -> None:
        """Backfill metadata Field rows for system columns that exist in the
        physical table but never got registered. Hit on imported tables (the
        import path used to skip system fields) and any other legacy table
        that's missing the id / audit metadata."""
        existing_fields, _ = await self.field_repo.list_by_table(table_id)
        existing_names = {f.name for f in existing_fields}
        missing = [sf for sf in _SYSTEM_FIELD_DEFS if sf["name"] not in existing_names]
        if not missing:
            return
        for sf in missing:
            self.db.add(Field(
                table_id=table_id,
                is_system=True,
                is_indexed=False,
                **sf,
            ))
        await self.db.flush()

    async def update_table(self, table_id: str, data: TableUpdate, actor_id: str) -> Table:
        table = await self.get_table(table_id)
        from app.services.share_guard import assert_table_not_replica
        assert_table_not_replica(table, "edit this table")
        updates = data.model_dump(exclude_none=True)

        # A rename has to respect the same org-wide uniqueness `create_table`
        # enforces, or a rename could reintroduce the ambiguity that name-based
        # lookups (workflows, Builder AI, pickers) rely on being absent.
        new_name = (updates.get("name") or "").strip()
        if new_name and new_name.lower() != (table.name or "").strip().lower():
            clash = (await self.db.execute(
                select(Table.id).where(
                    Table.org_id == table.org_id,
                    Table.id != table_id,
                    func.lower(func.trim(Table.name)) == new_name.lower(),
                )
            )).first()
            if clash:
                raise ConflictError(
                    f"A table named '{new_name}' already exists in this organization."
                )

        if "display_field" in updates:
            col = (updates["display_field"] or "").strip().lower()
            if col:
                names = {
                    n.lower() for (n,) in (await self.db.execute(
                        text("SELECT name FROM fields WHERE table_id = :tid"), {"tid": table_id}
                    )).all()
                }
                if col not in names:
                    raise ValidationError(f"Title column '{col}' isn't a column of this table.")
                updates["display_field"] = col
            else:
                # "" → back to automatic (repo.update skips None, so set directly).
                updates.pop("display_field")
                table.display_field = None

        before = {"name": table.name}
        updated = await self.table_repo.update(table, **updates)
        after = {"name": updated.name}

        await emit_event(
            db=self.db,
            org_id=table.org_id,
            event_category=EventCategory.SCHEMA,
            event_type="TABLE_UPDATED",
            actor_id=actor_id,
            app_id=self.acting_app_id,
            resource_type="table",
            resource_id=table_id,
            before=before,
            after=after,
        )

        return updated

    async def delete_table(self, table_id: str, actor_id: str) -> None:
        table = await self.get_table(table_id)
        if table.share_subscription_id:
            # Deleting a replica is unsubscribing: the share ends, then the copy goes.
            from app.services.share_service import ShareService
            await ShareService(self.db).end_for_deleted_replica(table, actor_id)

        # Refuse before any side effect below runs: a linked table makes the
        # DROP fail, and by then the attachments would already be gone.
        referencing = await self.provisioning.referencing_tables(table.physical_table_name)
        if referencing:
            names = {
                phys: display or name
                for phys, display, name in (await self.db.execute(
                    select(Table.physical_table_name, Table.display_name, Table.name)
                    .where(Table.physical_table_name.in_(referencing))
                )).all()
            }
            listed = ", ".join(names.get(p, p) for p in referencing)
            raise ConflictError(
                f"'{table.display_name or table.name}' can't be deleted while other "
                f"tables link to it: {listed}. Delete those tables, or the fields "
                "that link here, first."
            )

        await emit_event(
            db=self.db,
            org_id=table.org_id,
            event_category=EventCategory.SCHEMA,
            event_type=EventType.TABLE_DELETED,
            actor_id=actor_id,
            app_id=self.acting_app_id,
            resource_type="table",
            resource_id=table_id,
            before={"name": table.name, "physical_table_name": table.physical_table_name},
        )

        # record_comments.table_id lost its CASCADE when comments moved to the
        # shard — schedule the equivalent delete, run after this commits.
        from app.services.data_plane_sweeper import DataPlaneSweeper
        await DataPlaneSweeper(self.db).schedule_table(table.org_id, table_id)

        # Attachments stamped to this table (record_id is only ever stamped
        # together with table_id) have no FK to it, so nothing else removes
        # them — remove the rows and queue their blobs for the sweeper, before
        # the physical table goes. Routed to the org's shard because
        # `attachments` is a data-plane table; `control_db` is where the
        # deletion-queue rows belong.
        from app.db.routing import data_db
        from app.services.blob_cleanup_service import delete_table_attachments
        data_session = await data_db(self.db, table.org_id)
        await delete_table_attachments(data_session, table_id, control_db=self.db)

        await self.provisioning.drop_physical_table(table.physical_table_name)
        await self.table_repo.delete(table)

    async def list_tables_by_app(
        self, app_id: str | None, offset: int = 0, limit: int = 50, *, org_id: str | None = None,
    ) -> tuple[list[Table], int]:
        """Every table visible to this app — its own plus the rest of the org's.
        Apps in an org share one schema, so there is nothing to opt into."""
        return await self.table_repo.list_visible_to_app(app_id=app_id, offset=offset, limit=limit, org_id=org_id)
