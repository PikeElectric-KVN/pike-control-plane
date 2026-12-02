import re

from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit.emitter import emit_event
from app.audit.events import EventCategory, EventType
from app.core.actor import ActorContext
from app.core.errors import NotFoundError, PikeException, ValidationError
from app.core.tokens import is_unresolved_token_string
from app.models.field import Field as FieldModel
from app.models.form import Form, FormField
from app.repositories.form_repo import FormRepository, FormFieldRepository
from app.schemas.form import FormCreate, FormFieldCreate, FormFieldUpdate, FormUpdate

# Matches an unresolved template token like {{current_user}} or {{today}}.
# Pattern uses a possessive-style negated class ([^}]+) to avoid backtracking.
_UNRESOLVED_TOKEN_RE = re.compile(r"\{\{[^{}]+\}\}")

# "Read-only" is a flag, not a field type. Builders (and the AI builder, before
# it could set the flag) have written it into `field_type_override`, which made
# the form treat a User / Lookup / Relation field as an unknown type and draw a
# plain text box. Normalise it to the flag on the way in.
READONLY_OVERRIDE_ALIASES = {"readonly", "read_only", "read-only", "locked"}


def normalize_form_field_override(updates: dict) -> dict:
    ov = updates.get("field_type_override")
    if isinstance(ov, str) and ov.strip().lower() in READONLY_OVERRIDE_ALIASES:
        updates = {**updates, "field_type_override": None, "is_readonly": True}
    return updates


class FormService:
    def __init__(self, db: AsyncSession):
        self.db = db
        self.form_repo = FormRepository(db)
        self.form_field_repo = FormFieldRepository(db)

    async def _get_org_id(self, app_id: str) -> str:
        result = await self.db.execute(text("SELECT org_id FROM apps WHERE id = :id"), {"id": app_id})
        row = result.fetchone()
        return row[0] if row else ""

    async def create_form(self, app_id: str, data: FormCreate, actor_id: str | None = None) -> Form:
        form = await self.form_repo.create(
            app_id=app_id,
            table_id=data.table_id,
            name=data.name,
            description=data.description,
            is_public=data.is_public,
        )
        org_id = await self._get_org_id(app_id)
        await emit_event(
            db=self.db, org_id=org_id, event_category=EventCategory.ADMIN,
            event_type=EventType.FORM_CREATED, actor_id=actor_id, app_id=app_id,
            resource_type="form", resource_id=form.id,
            after={"name": form.name, "table_id": form.table_id},
        )
        return form

    async def get_form(self, form_id: str) -> Form:
        form = await self.form_repo.get_by_id(form_id)
        if not form:
            raise NotFoundError(f"Form {form_id} not found")
        return form

    async def update_form(self, form_id: str, data: FormUpdate, actor_id: str | None = None) -> Form:
        form = await self.get_form(form_id)
        before = {"name": form.name}
        updates = data.model_dump(exclude_none=True)
        updated = await self.form_repo.update(form, **updates)
        org_id = await self._get_org_id(form.app_id)
        await emit_event(
            db=self.db, org_id=org_id, event_category=EventCategory.ADMIN,
            event_type=EventType.FORM_UPDATED, actor_id=actor_id, app_id=form.app_id,
            resource_type="form", resource_id=form_id,
            before=before, after={"name": updated.name},
        )
        return updated

    async def delete_form(self, form_id: str, actor_id: str | None = None) -> None:
        form = await self.get_form(form_id)
        org_id = await self._get_org_id(form.app_id)
        await emit_event(
            db=self.db, org_id=org_id, event_category=EventCategory.ADMIN,
            event_type=EventType.FORM_DELETED, actor_id=actor_id, app_id=form.app_id,
            resource_type="form", resource_id=form_id,
            before={"name": form.name},
        )
        await self.form_repo.delete(form)

    async def list_forms_by_app(self, app_id: str, offset: int = 0, limit: int = 50) -> tuple[list[Form], int]:
        return await self.form_repo.list_by_app(app_id=app_id, offset=offset, limit=limit)

    async def add_form_field(self, form_id: str, data: FormFieldCreate) -> FormField:
        return await self.form_field_repo.create(
            form_id=form_id,
            field_id=data.field_id,
            display_order=data.display_order,
            is_required=data.is_required,
            is_readonly=data.is_readonly,
            label=data.label,
            visibility_condition=data.visibility_condition,
            step_number=data.step_number,
            validation_rules=data.validation_rules,
        )

    async def get_form_field(self, form_field_id: str) -> FormField:
        ff = await self.form_field_repo.get_by_id(form_field_id)
        if not ff:
            raise NotFoundError(f"FormField {form_field_id} not found")
        return ff

    async def update_form_field(self, form_field_id: str, data: FormFieldUpdate) -> FormField:
        ff = await self.get_form_field(form_field_id)
        # exclude_unset (not exclude_none) so the caller can clear a column
        # by explicitly sending null — needed for lookup_id when the user
        # switches the field-type override away from "lookup".
        updates = normalize_form_field_override(data.model_dump(exclude_unset=True))
        return await self.form_field_repo.update(ff, **updates)

    async def delete_form_field(self, form_field_id: str) -> None:
        ff = await self.get_form_field(form_field_id)
        await self.form_field_repo.delete(ff)

    async def list_form_fields(self, form_id: str) -> list[FormField]:
        return await self.form_field_repo.list_by_form(form_id)

    async def submit_form(
        self,
        form_id: str,
        field_values: dict,
        child_records: dict,
        submitter_id: str,
        record_id: str | None = None,
        context_values: dict | None = None,
        child_deletes: dict | None = None,
        *,
        submitter: ActorContext | None = None,
        blocked_columns: set[str] | None = None,
    ) -> dict:
        """Map submitted field_id → value to column names, insert parent record, then child records.

        Defaults (default rules, field defaults, lookup/user auto-fill) are
        applied by the record pipeline with the submitter as the actor, so
        ``{{current_user}}`` and friends resolve server-side even when the
        browser never pre-filled them.
        """
        from app.services.record_service import RecordService

        actor = submitter or ActorContext(id=submitter_id)

        form = await self.get_form(form_id)
        form_fields = await self.list_form_fields(form_id)

        # Bulk-fetch field metadata for all form_fields
        field_ids = [ff.field_id for ff in form_fields]
        result = await self.db.execute(select(FieldModel).where(FieldModel.id.in_(field_ids)))
        fields_by_id = {f.id: f for f in result.scalars().all()}

        # Build record_data keyed by column name — only include fields belonging to form.table_id
        # (child section fields belong to other tables and must not be merged into parent record_data)

        record_data: dict = {}
        for ff in form_fields:
            field = fields_by_id.get(ff.field_id)
            if field and field.table_id == form.table_id and ff.field_id in field_values:
                val = field_values[ff.field_id]
                # Discard unresolved token strings the browser forwarded
                # (e.g. "{{current_user}}") so the server-side default fills
                # the column instead of the literal text.
                if is_unresolved_token_string(val) or (
                    ff.is_readonly and isinstance(val, str) and _UNRESOLVED_TOKEN_RE.search(val)
                ):
                    continue
                record_data[field.name] = val

        # Apply context_values (field name → value) — these bypass form field validation
        # and are used to force values like the kanban column field during card creation
        if context_values:
            for col_name, col_val in context_values.items():
                if col_name not in record_data:
                    record_data[col_name] = col_val

        # Columns read-only / hidden for the submitter's role can't be written
        # from a form either — drop them; defaults and link fills still apply.
        if blocked_columns:
            blocked = {c.lower() for c in blocked_columns}
            record_data = {k: v for k, v in record_data.items() if k.lower() not in blocked}

        # The form's app is the acting app: its rules apply, other apps' don't.
        record_service = RecordService(self.db, acting_app_id=form.app_id)
        org_id = await self._get_org_id(form.app_id)

        if record_id:
            # ── Update mode: update existing record ─────────────────────────
            await self._evaluate_form_rules(
                form_fields=form_fields,
                field_values=field_values,
                record_data=record_data,
                operation="update",
            )
            # Only validate required fields that were explicitly submitted
            for ff in form_fields:
                field = fields_by_id.get(ff.field_id)
                if not field or ff.field_id not in field_values:
                    continue
                is_required = ff.is_required or field.is_required
                value = field_values.get(ff.field_id, "")
                if is_required and not str(value).strip():
                    label = ff.label or field.name
                    raise ValidationError(f'"{label}" is required.')

            try:
                updated_record = await record_service.update_record(
                    form.table_id, record_id, record_data,
                    actor=actor, strip_readonly=False, form_id=form.id,
                )
            except IntegrityError as exc:
                orig = str(exc.orig).lower() if exc.orig else str(exc).lower()
                col = _extract_column_from_integrity_error(orig, fields_by_id)
                raise PikeException(
                    code="DUPLICATE_VALUE",
                    message=f'A record with this {col} already exists. Please use a unique value.' if col
                            else "A record with one of these values already exists.",
                    status_code=422,
                )

            # Process child sections (insert/update/delete) for the updated parent.
            await self._apply_child_section_changes(
                form=form,
                parent_id=record_id,
                child_records=child_records,
                child_deletes=child_deletes or {},
                record_service=record_service,
                submitter_id=submitter_id,
                actor=actor,
            )

            await emit_event(
                db=self.db, org_id=org_id, event_category=EventCategory.DATA,
                event_type=EventType.RECORD_UPDATED, actor_id=submitter_id, app_id=form.app_id,
                resource_type="record", resource_id=record_id,
                after={"form_name": form.name, "updated_fields": list(record_data.keys())},
            )
            return updated_record

        # ── Create mode: fill defaults, validate, then insert ─────────────────
        # Defaults first so a required field the server fills (e.g. Owner =
        # logged-in user) isn't reported missing. Form submits keep write
        # access to read-only columns (strip_readonly=False) as before.
        filled = await record_service.build_insert_values(
            form.table_id, record_data, actor=actor, strip_readonly=False, form_id=form.id,
        )
        for ff in form_fields:
            field = fields_by_id.get(ff.field_id)
            if not field or field.table_id != form.table_id:
                continue
            is_required = ff.is_required or field.is_required
            if not is_required:
                continue
            value = filled.get(field.name.lower())
            if value is None or not str(value).strip():
                label = ff.label or field.name
                raise ValidationError(f'"{label}" is required.')

        await self._evaluate_form_rules(
            form_fields=form_fields,
            field_values=field_values,
            record_data=filled,
            operation="create",
        )

        try:
            parent_record = await record_service.create_record(
                form.table_id, filled, actor=actor, strip_readonly=False,
                form_id=form.id, prefilled=True,
            )
        except IntegrityError as exc:
            orig = str(exc.orig).lower() if exc.orig else str(exc).lower()
            if "unique" in orig or "duplicate" in orig:
                col = _extract_column_from_integrity_error(orig, fields_by_id)
                if col:
                    raise PikeException(
                        code="DUPLICATE_VALUE",
                        message=f'A record with this {col} already exists. Please use a unique value.',
                        status_code=422,
                    )
                raise PikeException(
                    code="DUPLICATE_VALUE",
                    message="A record with one of these values already exists. Please check unique fields.",
                    status_code=422,
                )
            if "not null" in orig or "notnull" in orig:
                raise PikeException(
                    code="MISSING_REQUIRED",
                    message="A required field is missing a value.",
                    status_code=422,
                )
            raise PikeException(
                code="RECORD_CREATE_FAILED",
                message="Could not save the record. Please check your inputs and try again.",
                status_code=422,
            )

        parent_id = parent_record.get("id")

        # Process child sections (insert/update/delete) for the newly-created parent.
        await self._apply_child_section_changes(
            form=form,
            parent_id=parent_id,
            child_records=child_records,
            child_deletes=child_deletes or {},
            record_service=record_service,
            submitter_id=submitter_id,
            actor=actor,
        )

        # Audit form submission
        await emit_event(
            db=self.db, org_id=org_id, event_category=EventCategory.DATA,
            event_type=EventType.FORM_SUBMITTED, actor_id=submitter_id, app_id=form.app_id,
            resource_type="form", resource_id=form_id,
            after={"record_id": parent_id, "form_name": form.name},
        )

        return parent_record

    async def _evaluate_form_rules(
        self,
        *,
        form_fields: list[FormField],
        field_values: dict,
        record_data: dict,
        operation: str = "create",
    ) -> None:
        """Run validation rules bound to this form's fields.

        An error-severity failure raises ValidationError with the rendered
        template. Default-kind rules are not handled here any more — the
        record pipeline (`RecordService.build_insert_values`) applies them
        for forms, grids, the API, imports and workflows alike.
        """
        from app.models.rule import RuleBinding, Rule
        from app.services.rule_service import RuleService, resolve_binding_params

        form_field_ids = [ff.id for ff in form_fields]
        if not form_field_ids:
            return
        bindings_result = await self.db.execute(
            select(RuleBinding, Rule)
            .join(Rule, Rule.id == RuleBinding.rule_id)
            .where(
                RuleBinding.scope == "form_field",
                RuleBinding.scope_id.in_(form_field_ids),
                Rule.kind == "validation",
            )
            .order_by(RuleBinding.sort_order, RuleBinding.created_at)
        )
        bindings_with_rules = bindings_result.all()
        if not bindings_with_rules:
            return

        # Context the rule sees: column-keyed values (including any defaults
        # already applied) + the raw field_values keyed by form_field_id.
        # Either source works in a binding's params.
        ctx: dict = {**record_data, **field_values}

        rule_service = RuleService(self.db)
        for binding, rule in bindings_with_rules:
            if binding.disabled or (binding.fire_on or "always") not in ("always", operation):
                continue
            params = resolve_binding_params(binding, context=ctx)
            outcome = await rule_service.evaluate_rule(rule, params=params, row=ctx)
            if outcome.get("fails") and rule.severity == "error":
                msg = outcome.get("rendered_message") or (
                    rule.error_message_template or f'Rule "{rule.name}" failed.'
                )
                raise ValidationError(msg)

    async def _apply_child_section_changes(
        self,
        *,
        form: "Form",
        parent_id: str | None,
        child_records: dict,
        child_deletes: dict,
        record_service: "RecordService",
        submitter_id: str,
        actor: ActorContext | None = None,
    ) -> None:
        """Apply child-section changes (insert/update/delete) for a parent record.

        Called from both create- and update-mode of submit_form so that child
        rows are persisted in either path. Rows with a non-empty `id` field are
        UPDATED; rows without are INSERTED with FK = parent_id; ids in
        child_deletes are DELETED first (so re-adding the same row works).
        """
        child_sections = form.child_sections or []
        for section in child_sections:
            section_id = section.get("id", "")
            rows = child_records.get(section_id, [])
            delete_ids = child_deletes.get(section_id, [])
            child_table_id = section.get("child_table_id")
            fk_column = section.get("fk_column")
            if not child_table_id or not fk_column:
                continue

            # 1) Deletes first
            for child_id in delete_ids:
                try:
                    await record_service.delete_record(child_table_id, str(child_id), actor_id=submitter_id)
                except Exception as exc:
                    raise PikeException(
                        code="CHILD_RECORD_ERROR",
                        message=f"Failed to delete a child record: {exc}",
                        status_code=422,
                    )

            if not parent_id:
                continue

            # 2) Inserts + updates
            for row in rows:
                # Strip empty cells so DB defaults / nulls win
                row_data = {k: v for k, v in row.items() if k != "id" and v is not None and str(v).strip() != ""}
                child_id = row.get("id")
                try:
                    if child_id:
                        # Update existing child record. Don't override the FK on update.
                        await record_service.update_record(
                            child_table_id, str(child_id), row_data, actor_id=submitter_id, actor=actor,
                        )
                    else:
                        # Insert new child record. Set FK to current parent.
                        row_data[fk_column] = str(parent_id)
                        await record_service.create_record(
                            child_table_id, row_data, actor_id=submitter_id, actor=actor,
                        )
                except Exception as exc:
                    raise PikeException(
                        code="CHILD_RECORD_ERROR",
                        message=f"Failed to save a child record: {exc}",
                        status_code=422,
                    )


def _extract_column_from_integrity_error(msg: str, fields_by_id: dict) -> str | None:
    """Try to find a human-readable field name from a DB integrity error message."""
    import re
    # PostgreSQL: 'duplicate key value violates unique constraint "tbl_xxx_column_name_key"'
    match = re.search(r"unique constraint failed:\s*\S+\.(\w+)", msg)
    if match:
        col_name = match.group(1)
    else:
        match = re.search(r'"(\w+?)_key"', msg)
        col_name = match.group(1).split("_")[-1] if match else None

    if not col_name:
        return None
    # Try to map column name back to a friendly label
    for field in fields_by_id.values():
        if field.name == col_name:
            return field.name.replace("_", " ")
    return col_name.replace("_", " ")
