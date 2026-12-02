from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import text

from app.audit.emitter import emit_event
from app.audit.events import EventCategory, EventType
from app.core.errors import NotFoundError, PikeException
from app.core.tokens import KNOWN_TOKENS, find_unknown_tokens
from app.models.field import Field
from app.models.table import Table
from app.repositories.field_repo import FieldRepository
from app.repositories.table_repo import TableRepository
from app.schemas.field import FieldCreate, FieldUpdate
from app.services._naming import schema_of
from app.services.formula_service import validate_formula
from app.services.provisioning_service import ProvisioningService


def _auto_populate_dicts(rules) -> list[dict] | None:
    if rules is None:
        return None
    out = []
    for r in rules:
        d = r.model_dump(exclude_none=True) if hasattr(r, "model_dump") else dict(r)
        out.append(d)
    return out


class FieldService:
    def __init__(self, db: AsyncSession, acting_app_id: str | None = None):
        self.db = db
        self.field_repo = FieldRepository(db)
        self.table_repo = TableRepository(db)
        self.provisioning = ProvisioningService(db)
        # Audit attribution only — a table names an org, not an app, so the app
        # a schema change was made from has to come from the caller. Nullable in
        # `audit_events`; callers without app context leave it None rather than
        # attributing the change to an arbitrary app.
        self.acting_app_id = acting_app_id

    async def _get_table_field_names(self, table_id: str) -> list[str]:
        result = await self.db.execute(
            text("SELECT name FROM fields WHERE table_id = :tid"), {"tid": table_id}
        )
        return [row[0] for row in result.fetchall()]

    async def _validate_default_and_fill(
        self,
        table_id: str,
        *,
        field_name: str,
        field_type: str,
        default_value: str | None,
        auto_populate: list[dict] | None,
        formula: str | None = None,
        related_table_id: str | None = None,
        link_config: dict | None = None,
        check_link_config: bool = False,
    ) -> None:
        """Reject defaults with made-up tokens and link settings that can't work.

        Unknown tokens used to be stored verbatim and written into every new
        row as literal text, and fill maps pointing at nothing silently did
        nothing — fail loudly instead, saying what *is* valid.
        """
        from app.services.link_service import USER_SOURCES, effective_link

        def bad(code: str, message: str) -> PikeException:
            return PikeException(code=code, message=message, status_code=422)

        unknown = find_unknown_tokens(default_value)
        if unknown:
            raise bad(
                "UNKNOWN_TOKEN",
                f"Unknown token {', '.join(unknown)} in default value. "
                f"Valid tokens: {', '.join(KNOWN_TOKENS)}.",
            )

        table = await self.table_repo.get_by_id(table_id)
        org_id = table.org_id if table else None

        if check_link_config and link_config:
            kind = link_config.get("kind")
            if kind not in (None, "user", "table", "lookup"):
                raise bad("INVALID_LINK", "Link `kind` must be user, table or lookup.")
            if kind == "table" or link_config.get("table_id"):
                target = await self.table_repo.get_by_id(link_config.get("table_id") or "")
                if kind == "table" and (target is None or target.org_id != org_id):
                    raise bad("INVALID_LINK", "A table link needs `table_id` of a table in this organization.")
            if kind == "lookup" or link_config.get("lookup_id"):
                from app.models.lookup import Lookup
                from app.models.app import App
                lk = await self.db.get(Lookup, link_config.get("lookup_id") or "")
                lk_org = lk.org_id if lk else None
                if lk is not None and lk_org is None and lk.app_id:
                    lk_org = (await self.db.get(App, lk.app_id)).org_id
                if kind == "lookup" and (lk is None or lk_org != org_id):
                    raise bad("INVALID_LINK", "A lookup link needs `lookup_id` of a lookup list in this organization.")

        link = effective_link(
            field_type=field_type, formula=formula, related_table_id=related_table_id,
            link_config=link_config, auto_populate=auto_populate,
        )
        linked_cols: set[str] | None = None
        if link is not None and link.kind == "table" and link.target_id:
            linked_cols = {n.lower() for n in await self._get_table_field_names(link.target_id)} | {"id"}
            disp = (link.display_field or "").lower()
            if check_link_config and disp and disp not in linked_cols:
                raise bad("INVALID_LINK", f"Display column '{link.display_field}' isn't on the linked table.")

        if not auto_populate:
            return
        if link is None:
            raise bad(
                "INVALID_AUTO_POPULATE",
                "\"Also fill\" needs a link column — a user, lookup or table link. "
                "Set what this column links to first.",
            )
        columns = {n.lower() for n in await self._get_table_field_names(table_id)}
        own = field_name.lower()
        for entry in auto_populate:
            target = (entry.get("target_field_name") or "").lower()
            source = entry.get("source")
            src_col = (entry.get("source_column") or "").lower()
            if not target or target not in columns:
                raise bad(
                    "INVALID_AUTO_POPULATE",
                    f"Auto-fill target column '{entry.get('target_field_name')}' doesn't exist on this table.",
                )
            if target == own:
                raise bad("INVALID_AUTO_POPULATE", "A field can't auto-fill itself.")
            if source not in (None, link.kind):
                raise bad(
                    "INVALID_AUTO_POPULATE",
                    f"This column links to a {link.kind}; an auto-fill entry can't take its value from a {source}.",
                )
            if not src_col:
                raise bad("INVALID_AUTO_POPULATE", "Each auto-fill entry needs a `source_column`.")
            if link.kind == "user" and src_col not in USER_SOURCES:
                raise bad(
                    "INVALID_AUTO_POPULATE",
                    f"User auto-fill source must be one of {', '.join(USER_SOURCES)} "
                    f"(got '{entry.get('source_column')}').",
                )
            if link.kind == "table" and linked_cols is not None and src_col not in linked_cols:
                raise bad(
                    "INVALID_AUTO_POPULATE",
                    f"'{entry.get('source_column')}' isn't a column of the linked table.",
                )

    async def create_field(self, table_id: str, data: FieldCreate, actor_id: str) -> Field:
        table = await self.table_repo.get_by_id(table_id)
        if not table:
            raise NotFoundError(f"Table {table_id} not found")
        from app.services.share_guard import assert_table_not_replica
        assert_table_not_replica(table, "add fields to this table")

        auto_populate = _auto_populate_dicts(data.auto_populate) or None
        default_value = (data.default_value or "").strip() or None
        link_config = data.link_config.model_dump(exclude_none=True) if data.link_config else None
        await self._validate_default_and_fill(
            table_id, field_name=data.name, field_type=data.field_type,
            default_value=default_value, auto_populate=auto_populate,
            formula=data.formula, related_table_id=data.related_table_id,
            link_config=link_config, check_link_config=True,
        )

        if data.field_type == "formula":
            if not data.formula:
                raise PikeException(code="INVALID_FORMULA", message="Formula expression is required for formula fields", status_code=422)
            field_names = await self._get_table_field_names(table_id)
            ok, err = validate_formula(data.formula, field_names)
            if not ok:
                raise PikeException(code="INVALID_FORMULA", message=err or "Invalid formula", status_code=422)

        # Sequence fields are inherently read-only — the value is generated
        # server-side. Force the flag so they render correctly across
        # surfaces without the user having to set it.
        force_readonly = data.is_readonly or data.field_type == "sequence"
        seq_dict = data.sequence_config.model_dump() if data.sequence_config else None

        field = await self.field_repo.create(
            table_id=table_id,
            name=data.name.lower(),
            label=data.label,
            field_type=data.field_type,
            is_required=data.is_required,
            is_unique=data.is_unique,
            is_indexed=data.is_indexed,
            is_readonly=force_readonly,
            formula=data.formula,
            display_order=data.display_order,
            related_table_id=data.related_table_id,
            sequence_config=seq_dict,
            attachment_storage=data.attachment_storage,
            default_value=default_value,
            auto_populate=auto_populate,
            link_config=link_config or None,
            linked_form_id=data.linked_form_id,
            result_format=data.result_format,
        )

        # Provision the backing Postgres SEQUENCE for sequence fields.
        if data.field_type == "sequence":
            cfg = data.sequence_config
            start = cfg.start if cfg else 1
            increment = cfg.increment if cfg else 1
            await self.provisioning.create_sequence(
                field.id, start=start, increment=increment,
                schema=schema_of(table.physical_table_name),
            )

        # Add column to physical table (skip for formula fields)
        if data.field_type != "formula":
            if data.field_type == "relation" and data.related_table_id:
                # Look up the physical table name of the related table
                related_table = await self.table_repo.get_by_id(data.related_table_id)
                if related_table:
                    await self.provisioning.add_fk_column(
                        table.physical_table_name,
                        field.name,
                        related_table.physical_table_name,
                    )
                else:
                    await self.provisioning.add_column(
                        table.physical_table_name,
                        field.name,
                        "text",
                    )
            else:
                await self.provisioning.add_column(
                    table.physical_table_name,
                    field.name,
                    field.field_type,
                    is_unique=data.is_unique,
                    is_indexed=data.is_indexed,
                )

        await emit_event(
            db=self.db,
            org_id=table.org_id,
            event_category=EventCategory.SCHEMA,
            event_type=EventType.FIELD_ADDED,
            actor_id=actor_id,
            app_id=self.acting_app_id,
            resource_type="field",
            resource_id=field.id,
            after={
                "name": field.name,
                "field_type": field.field_type,
                "table_id": table_id,
            },
        )

        return field

    async def get_field(self, field_id: str) -> Field:
        field = await self.field_repo.get_by_id(field_id)
        if not field:
            raise NotFoundError(f"Field {field_id} not found")
        return field

    async def update_field(self, field_id: str, data: FieldUpdate, actor_id: str) -> Field:
        field = await self.get_field(field_id)
        table = await self.table_repo.get_by_id(field.table_id)
        from app.services.share_guard import assert_field_not_shared, assert_table_not_replica
        assert_table_not_replica(table, "edit this table's fields")
        new_type = getattr(data, "field_type", None)
        if new_type and new_type != field.field_type:
            await assert_field_not_shared(self.db, field.id, f"change the type of '{field.name}'")
        new_name = (getattr(data, "name", None) or "").strip()
        if new_name and new_name.lower() != (field.name or "").lower():
            await assert_field_not_shared(self.db, field.id, f"rename '{field.name}'")

        before = {"name": field.name, "field_type": field.field_type}
        updates = data.model_dump(exclude_none=True)
        # default_value / auto_populate can be *cleared* by sending null (or
        # "" / []) explicitly; other keys keep "null = leave unchanged".
        clear: set[str] = set()
        for key in ("default_value", "auto_populate", "link_config"):
            if key not in data.model_fields_set:
                continue
            value = getattr(data, key)
            if value is None or value == "" or value == []:
                updates.pop(key, None)
                clear.add(key)
        if "default_value" in updates:
            updates["default_value"] = updates["default_value"].strip() or None
            if updates["default_value"] is None:
                updates.pop("default_value")
                clear.add("default_value")
        if "auto_populate" in updates:
            updates["auto_populate"] = _auto_populate_dicts(data.auto_populate)
        if "link_config" in updates:
            updates["link_config"] = data.link_config.model_dump(exclude_none=True) or None
            if updates["link_config"] is None:
                updates.pop("link_config")
                clear.add("link_config")

        def _eff(key: str):
            if key in clear:
                return None
            return updates[key] if key in updates else getattr(field, key)

        await self._validate_default_and_fill(
            field.table_id,
            field_name=updates.get("name", field.name),
            field_type=updates.get("field_type", field.field_type),
            default_value=updates.get("default_value"),
            # Validate the fill map the field will END UP with when the map or
            # the link it follows is being edited. (A bare type change leaves
            # stale entries alone — fills ignore entries that don't fit the
            # link — rather than blocking the change.)
            auto_populate=(
                _eff("auto_populate") if {"auto_populate", "link_config"} & set(updates) else None
            ),
            formula=_eff("formula"),
            related_table_id=_eff("related_table_id"),
            link_config=_eff("link_config"),
            check_link_config="link_config" in updates,
        )
        for key in clear:
            setattr(field, key, None)

        if "formula" in updates and updates["formula"] and field.field_type == "formula":
            field_names = await self._get_table_field_names(field.table_id)
            ok, err = validate_formula(updates["formula"], field_names)
            if not ok:
                raise PikeException(code="INVALID_FORMULA", message=err or "Invalid formula", status_code=422)

        # Handle rename on physical table (formula fields have no physical column)
        if "name" in updates and updates["name"] != field.name and table and field.field_type != "formula":
            await self.provisioning.rename_column(
                table.physical_table_name,
                field.name,
                updates["name"],
            )

        # Handle type change — issue DDL so the physical column tracks the
        # metadata. Strict cast: ALTER fails if any row holds data that can't
        # be cast to the new type. Converting AWAY from a removed/computed type
        # (relation / lookup / formula) to a supported Postgres type is allowed
        # so legacy columns can be migrated:
        #   • formula  — had no physical column → ADD COLUMN of the new type
        #   • relation — VARCHAR(36) + a FK      → DROP the FK, clear the link,
        #                then ALTER the column type
        #   • lookup / legacy (currency/select…) → ALTER COLUMN TYPE
        # Converting INTO relation/formula/lookup isn't supported on this path
        # (those need the Add Field provisioning) — leave the column untouched.
        # Post-rename column name so all DDL below targets the right column.
        target_col = updates.get("name", field.name)
        new_type = updates.get("field_type")
        if new_type is not None and new_type != field.field_type and table:
            # Use the post-rename column name so the DDL targets the right column.
            col_name = target_col
            if new_type in ("formula", "relation", "lookup"):
                pass
            elif field.field_type == "formula":
                await self.provisioning.add_column(
                    table.physical_table_name, col_name, new_type
                )
            elif field.field_type == "relation":
                await self.provisioning.drop_fk_constraint(
                    table.physical_table_name, col_name
                )
                await self.provisioning.alter_column_type(
                    table.physical_table_name, col_name, new_type
                )
                # No longer a relation column — clear the link metadata. Set on
                # the ORM object directly: field_repo.update skips None kwargs.
                field.related_table_id = None
            else:
                await self.provisioning.alter_column_type(
                    table.physical_table_name, col_name, new_type
                )

        # Reconcile UNIQUE / INDEX DDL when those flags change. Previously the
        # metadata was updated but no index/constraint was created or dropped,
        # so toggling "unique"/"index" on an existing field did nothing in the DB.
        eff_type = updates.get("field_type", field.field_type)
        if table and eff_type != "formula":
            new_unique = updates.get("is_unique", field.is_unique)
            new_indexed = updates.get("is_indexed", field.is_indexed)
            if new_unique != field.is_unique or new_indexed != field.is_indexed:
                await self.provisioning.apply_column_indexing(
                    table.physical_table_name,
                    target_col,
                    is_unique=bool(new_unique),
                    is_indexed=bool(new_indexed),
                )

        updated = await self.field_repo.update(field, **updates)

        await emit_event(
            db=self.db,
            org_id=table.org_id if table else "unknown",
            event_category=EventCategory.SCHEMA,
            event_type=EventType.FIELD_UPDATED,
            actor_id=actor_id,
            app_id=self.acting_app_id,
            resource_type="field",
            resource_id=field_id,
            before=before,
            after={"name": updated.name, "field_type": updated.field_type},
        )

        return updated

    async def delete_field(self, field_id: str, actor_id: str) -> None:
        field = await self.get_field(field_id)
        table = await self.table_repo.get_by_id(field.table_id)
        from app.services.share_guard import assert_field_not_shared, assert_table_not_replica
        assert_table_not_replica(table, "delete this table's fields")
        await assert_field_not_shared(self.db, field.id, f"delete '{field.name}'")

        await emit_event(
            db=self.db,
            org_id=table.org_id if table else "unknown",
            event_category=EventCategory.SCHEMA,
            event_type=EventType.FIELD_DELETED,
            actor_id=actor_id,
            app_id=self.acting_app_id,
            resource_type="field",
            resource_id=field_id,
            before={"name": field.name, "field_type": field.field_type},
        )

        # Drop column from physical table (skip for formula fields)
        if field.field_type != "formula" and table:
            await self.provisioning.drop_column(table.physical_table_name, field.name)

        # Sequence fields have a backing Postgres SEQUENCE — drop it so it
        # doesn't leak. The counter goes with the field by design (re-create
        # restarts from `start`).
        if field.field_type == "sequence":
            await self.provisioning.drop_sequence(
                field.id, schema=schema_of(table.physical_table_name) if table else None
            )

        await self.field_repo.delete(field)


    async def list_fields_by_table(self, table_id: str, offset: int = 0, limit: int = 500) -> tuple[list[Field], int]:
        return await self.field_repo.list_by_table(table_id=table_id, offset=offset, limit=limit)
