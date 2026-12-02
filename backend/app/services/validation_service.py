import re
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import ValidationError
from app.db.routing import data_db
from app.models.table_validation_rule import TableValidationRule
from app.repositories.validation_rule_repo import ValidationRuleRepository
from app.repositories.table_repo import TableRepository


class ValidationService:
    def __init__(self, db: AsyncSession):
        self.db = db
        self.repo = ValidationRuleRepository(db)

    async def validate(
        self,
        table_id: str,
        trigger: str,  # "create" | "update" | "delete"
        data: dict,
        record_id: str | None = None,
    ) -> None:
        """Evaluate all active rules for the given trigger. Raises ValidationError on failure."""
        rules = await self.repo.list_for_table(table_id)
        active = [r for r in rules if r.is_active and (r.trigger == trigger or r.trigger == "all")]
        if not active:
            return

        field_errors: dict[str, str] = {}
        is_update = trigger == "update"

        for rule in active:
            # For partial updates (PATCH), skip field-level rules where the field
            # is not present in the payload — the existing DB value is unchanged.
            if is_update and rule.field_name and rule.field_name not in data:
                continue
            error = await self._evaluate(rule, data, table_id, record_id)
            if error:
                key = rule.field_name or "__row__"
                field_errors[key] = error

        if field_errors:
            first_msg = next(iter(field_errors.values()))
            raise ValidationError(message=first_msg, field_errors=field_errors)

    async def _evaluate(
        self, rule: TableValidationRule, data: dict, table_id: str, record_id: str | None
    ) -> str | None:
        cfg = rule.rule_config or {}
        field = rule.field_name
        value = data.get(field) if field else None

        match rule.rule_type:
            case "required":
                if field and (value is None or value == ""):
                    return rule.error_message

            case "min_value":
                minimum = cfg.get("min")
                if field and value is not None and minimum is not None:
                    try:
                        if float(value) < float(minimum):
                            return rule.error_message
                    except (TypeError, ValueError):
                        pass

            case "max_value":
                maximum = cfg.get("max")
                if field and value is not None and maximum is not None:
                    try:
                        if float(value) > float(maximum):
                            return rule.error_message
                    except (TypeError, ValueError):
                        pass

            case "min_length":
                min_len = cfg.get("min")
                if field and value is not None and min_len is not None:
                    if len(str(value)) < int(min_len):
                        return rule.error_message

            case "max_length":
                max_len = cfg.get("max")
                if field and value is not None and max_len is not None:
                    if len(str(value)) > int(max_len):
                        return rule.error_message

            case "regex":
                pattern = cfg.get("pattern")
                if field and value is not None and pattern:
                    if not re.fullmatch(pattern, str(value)):
                        return rule.error_message

            case "unique":
                if field and value is not None:
                    table_repo = TableRepository(self.db)
                    table = await table_repo.get_by_id(table_id)
                    if table:
                        phys = table.physical_table_name
                        data_session = await data_db(self.db, table.org_id)
                        q = f'SELECT COUNT(*) FROM {phys} WHERE "{field}" = :val'
                        if record_id:
                            q += " AND id != :rid"
                            result = await data_session.execute(text(q), {"val": value, "rid": record_id})
                        else:
                            result = await data_session.execute(text(q), {"val": value})
                        count = result.scalar()
                        if count and count > 0:
                            return rule.error_message

            case "cross_field":
                # cfg: {"left_field": "...", "operator": "eq|ne|gt|lt|gte|lte", "right_field": "..."}
                left_field = cfg.get("left_field")
                right_field = cfg.get("right_field")
                operator = cfg.get("operator", "lte")
                if left_field and right_field:
                    left_val = data.get(left_field)
                    right_val = data.get(right_field)
                    if left_val is not None and right_val is not None:
                        failed = False
                        try:
                            lv, rv = float(left_val), float(right_val)
                            match operator:
                                case "eq": failed = lv != rv
                                case "ne": failed = lv == rv
                                case "gt": failed = lv <= rv
                                case "lt": failed = lv >= rv
                                case "gte": failed = lv < rv
                                case "lte": failed = lv > rv
                        except (TypeError, ValueError):
                            pass
                        if failed:
                            return rule.error_message

            case "custom_sql":
                # cfg: {"query": "SELECT 1 FROM {table} WHERE ..."}
                # Substitutions:
                #   {table}       → this table's physical name (quoted)
                #   {view:NAME}   → the saved view's SQL inlined as a subquery: (<sql_query>)
                #                   Views are looked up by (app_id, name) — the app the table belongs to.
                # Record fields are available as named params (:field_name).
                # :id is always bound to record_id (or empty string for creates).
                # Rule fails if the query returns any rows.
                raw_query = cfg.get("query", "").strip()
                if raw_query:
                    table_repo = TableRepository(self.db)
                    table = await table_repo.get_by_id(table_id)
                    if table:
                        sql = raw_query.replace("{table}", f'"{table.physical_table_name}"')
                        # The rule's SQL names physical tables (and saved-view
                        # SQL, which also names them), so it runs on the shard.
                        # The `views` lookup below stays on the control session:
                        # the view definition is configuration, only its text
                        # crosses over.
                        data_session = await data_db(self.db, table.org_id)

                        # Resolve {view:NAME} → (<view sql_query>). Matched against
                        # views in the table's ORG: the table names no app, and
                        # every app in an org queries one shared schema, so a view
                        # defined in any of them is a legitimate target here.
                        view_matches = list(re.finditer(r"\{view:([^}]+)\}", sql))
                        if view_matches:
                            for match in view_matches:
                                view_name = match.group(1).strip()
                                view_row = (await self.db.execute(
                                    text(
                                        "SELECT v.sql_query FROM views v "
                                        "JOIN apps a ON a.id = v.app_id "
                                        "WHERE a.org_id = :org AND v.name = :n LIMIT 1"
                                    ),
                                    {"org": table.org_id, "n": view_name},
                                )).fetchone()
                                if view_row and view_row[0]:
                                    # Wrap in parens so it composes as a subquery
                                    sql = sql.replace(match.group(0), f"({view_row[0]})")
                                else:
                                    return f"Validation rule references unknown view '{view_name}'"
                        # For partial updates, fetch the existing row so all columns
                        # (including those not in the PATCH payload) are available as params.
                        params: dict = {k: v for k, v in data.items()}
                        params.setdefault("id", record_id or "")
                        if record_id:
                            try:
                                existing = await data_session.execute(
                                    text(f'SELECT * FROM "{table.physical_table_name}" WHERE id = :id'),
                                    {"id": record_id},
                                )
                                row_existing = existing.mappings().fetchone()
                                if row_existing:
                                    # Existing values fill in any columns absent from the payload
                                    merged = {**row_existing, **params}
                                    params = merged
                            except Exception:
                                pass
                        try:
                            result = await data_session.execute(text(sql), params)
                            row = result.fetchone()
                            if row is not None:
                                return rule.error_message
                        except Exception as exc:  # surface SQL errors as validation errors
                            return f"Validation rule SQL error: {exc}"

        return None
