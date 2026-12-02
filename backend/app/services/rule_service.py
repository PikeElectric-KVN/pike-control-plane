"""Service layer for the shared rules engine.

Responsibilities:
  - CRUD over Rule / RuleBinding.
  - Predicate evaluation: substitute `{table}`, bind `:param_name`, run SQL.
  - Param resolution: turn a binding's `params` mapping into concrete values
    given a per-context input (form submission, grid edit, workflow record).

Trust model: predicates are admin-authored SQL. We bind parameters via
SQLAlchemy's `text(...).bindparams(...)` so values are never string-
interpolated; the predicate body itself is treated as trusted code (same
posture as workflow Python steps and tool code). Even so, we reject
predicates containing `;` or DML/DDL keywords at save time to make
mistakes harder.
"""
from __future__ import annotations

import re
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import bindparam, func, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit.emitter import emit_event
from app.core.actor import ActorContext
from app.core.tokens import KNOWN_TOKENS, find_unknown_tokens
from app.audit.events import EventCategory, EventType
from app.core.errors import NotFoundError, PikeException, ValidationError
from app.core.logger import get_logger
from app.models.rule import RULE_KINDS, RULE_SCOPES, RULE_SEVERITIES, Rule, RuleBinding
from app.models.table import Table
from app.schemas.rule import RuleCreate, RuleUpdate

logger = get_logger(__name__)


# Forbid raw multi-statement or schema-changing SQL in predicate bodies.
# Predicates are SELECT-only — anything that mutates is a bug or attack.
_FORBIDDEN_KEYWORDS = re.compile(
    r"\b(insert|update|delete|drop|alter|create|truncate|grant|revoke|"
    r"commit|rollback|savepoint|do|copy|vacuum|analyze)\b",
    re.IGNORECASE,
)


def _validate_predicate(sql: str) -> None:
    """Reject obviously-unsafe predicates at save time.

    The CHECK is intentionally crude — admins authoring predicates can
    still write bad queries, but they can't accidentally embed an UPDATE
    or chained statement that runs during evaluation.
    """
    if ";" in sql.strip().rstrip(";"):  # allow a single trailing semicolon
        raise ValidationError("Predicate SQL must be a single statement (no ';').")
    # Strip block + line comments before keyword scan so a comment with
    # the word "delete" doesn't trigger a false positive.
    stripped = re.sub(r"/\*.*?\*/|--[^\n]*", "", sql, flags=re.DOTALL)
    if _FORBIDDEN_KEYWORDS.search(stripped):
        raise ValidationError(
            "Predicate SQL must be SELECT-only — INSERT/UPDATE/DELETE/DDL "
            "keywords are not allowed in rule predicates."
        )


def _validate_severity(severity: str) -> str:
    if severity not in RULE_SEVERITIES:
        raise ValidationError(
            f"Invalid severity {severity!r}. Allowed: {', '.join(RULE_SEVERITIES)}."
        )
    return severity


def _validate_kind(kind: str) -> str:
    if kind not in RULE_KINDS:
        raise ValidationError(
            f"Invalid rule kind {kind!r}. Allowed: {', '.join(RULE_KINDS)}."
        )
    return kind


def _validate_formula_expressions(
    expression: str | None, formula_set: Any = None, field_names: list[str] | None = None,
) -> None:
    """Reject formula rules whose expressions can never evaluate.

    A bad expression used to save silently and then fail on every single row,
    rendering `#ERROR` in the grid with no path back to the rule that caused
    it. Only statically-impossible formulas are rejected — see
    `check_formula_syntax` for what is deliberately left to runtime.
    """
    from app.services.formula_service import formula_problem

    def _fail(what: str, err: str) -> None:
        raise ValidationError(
            f"{what} {err}. A Pike formula reads one record's own {{field}} "
            "references — to aggregate a related table (a rollup), save the "
            "aggregate as a View and link it to the rule with `view_name` / "
            "`view_id` instead of writing it as an expression."
        )

    err = formula_problem(expression, field_names)
    if err:
        _fail("Formula expression", err)
    cols_lc = {c.lower() for c in (field_names or [])}
    if isinstance(formula_set, list):
        for entry in formula_set:
            if not isinstance(entry, dict):
                continue
            target = str(entry.get("field") or "").strip()
            if field_names is not None and target and target.lower() not in cols_lc:
                raise ValidationError(
                    f"Formula assignment targets '{target}', which is not a column on this "
                    f"table. Columns: {', '.join(sorted(field_names))}."
                )
            err = formula_problem(entry.get("expression"), field_names)
            if err:
                _fail(f"Formula for '{target or '?'}'", err)


def _validate_scope(scope: str) -> str:
    if scope not in RULE_SCOPES:
        raise ValidationError(
            f"Invalid scope {scope!r}. Allowed: {', '.join(RULE_SCOPES)}."
        )
    return scope


class RuleService:
    async def _column_names(self, table_id: str | None) -> list[str] | None:
        """The columns of a rule's scope table — None for an unscoped rule, whose
        formula is checked for syntax only."""
        if not table_id:
            return None
        from app.models.field import Field
        rows = (await self.db.execute(select(Field.name).where(Field.table_id == table_id))).scalars().all()
        return list(rows) or None

    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    # ── CRUD ──────────────────────────────────────────────────────────────

    async def list_rules(self, app_id: str) -> list[tuple[Rule, int]]:
        """Return all rules for an app paired with their binding count."""
        # Subquery counting bindings per rule.
        binding_count = (
            select(RuleBinding.rule_id, func.count(RuleBinding.id).label("c"))
            .group_by(RuleBinding.rule_id)
            .subquery()
        )
        result = await self.db.execute(
            select(Rule, binding_count.c.c)
            .outerjoin(binding_count, Rule.id == binding_count.c.rule_id)
            .where(Rule.app_id == app_id)
            .order_by(Rule.name)
        )
        return [(row[0], int(row[1] or 0)) for row in result.all()]

    async def get_rule(self, rule_id: str) -> Rule:
        rule = await self.db.get(Rule, rule_id)
        if not rule:
            raise NotFoundError(f"Rule {rule_id} not found")
        return rule

    async def binding_count(self, rule_id: str) -> int:
        return int((await self.db.execute(
            select(func.count(RuleBinding.id)).where(RuleBinding.rule_id == rule_id)
        )).scalar_one())

    async def create_rule(
        self, app_id: str, data: RuleCreate, actor_id: str | None,
    ) -> Rule:
        _validate_kind(data.kind)
        _validate_severity(data.severity)
        # Default-kind rules don't run SQL — skip predicate validation and
        # require a default_value_template instead. Visibility-kind rules
        # require a structured predicate_json (evaluated client-side; see
        # rule.py docstring).
        if data.kind == "default":
            # A default rule sets either one value on the column it's bound to
            # (`default_value_template`) or several columns at once
            # (`default_set_json`). Both may be empty while the rule is a
            # draft — the record pipeline skips rules with nothing to write.
            await self._validate_default_payload(
                template=data.default_value_template,
                set_json=data.default_set_json,
                table_id=data.table_id,
            )
        elif data.kind == "visibility":
            if not isinstance(data.predicate_json, dict) or not data.predicate_json.get("operator"):
                raise ValidationError(
                    "Visibility-kind rules require `predicate_json` with at least an `operator`."
                )
        elif data.kind == "formula":
            # A formula rule computes from ONE of three sources: a Pike
            # expression, a per-field expression set, or a linked view (the
            # rollup path — the only one that can aggregate a child table).
            # `view_id` was missing from this check, so a correct view-backed
            # rollup was rejected unless the caller also invented an expression
            # — which is how `SUM(tasks.est_hours)` ended up stored on a rule
            # that already had a working view.
            has_expr = bool((data.formula_expression or "").strip())
            has_set = bool(data.formula_set_json)
            if not has_expr and not has_set and not data.view_id:
                raise ValidationError(
                    "Formula-kind rules require `formula_expression`, "
                    "`formula_set_json`, or `view_id`."
                )
            _validate_formula_expressions(
                data.formula_expression, data.formula_set_json,
                await self._column_names(data.table_id),
            )
        else:
            _validate_predicate(data.predicate_sql)
        name = data.name.strip()
        # Pre-check uq_rules_app_name so we return a clean 400 instead of
        # letting the INSERT fail with an IntegrityError → 500. Race with a
        # concurrent create is still caught by the IntegrityError handler
        # below as a backstop.
        existing = (await self.db.execute(
            select(Rule.id).where(Rule.app_id == app_id, Rule.name == name)
        )).scalar_one_or_none()
        if existing:
            raise ValidationError(
                f"A rule named '{name}' already exists in this app. Pick a different name."
            )

        rule = Rule(
            id=str(uuid.uuid4()),
            app_id=app_id,
            name=name,
            description=data.description,
            kind=data.kind,
            severity=data.severity,
            predicate_sql=data.predicate_sql or "",
            default_value_template=data.default_value_template,
            predicate_json=data.predicate_json,
            formula_expression=data.formula_expression,
            condition_json=data.condition_json,
            default_set_json=data.default_set_json,
            targets_json=data.targets_json,
            formula_sql=data.formula_sql,
            formula_set_json=data.formula_set_json,
            structured_predicate_json=data.structured_predicate_json,
            folder=data.folder,
            error_message_template=data.error_message_template,
            params_schema=data.params_schema,
            table_id=data.table_id,
            view_id=data.view_id,
            view_param_column=data.view_param_column,
            created_at=datetime.utcnow(),
            updated_at=datetime.utcnow(),
        )
        self.db.add(rule)
        try:
            await self.db.commit()
        except SQLAlchemyError as exc:
            await self.db.rollback()
            # Most likely the uq_rules_app_name race; map any DB integrity /
            # constraint failure to a friendly 400 so the UI can surface it.
            raise ValidationError(
                f"Could not save rule: {exc.__class__.__name__}. "
                "If you see 'duplicate key', another rule with this name already exists."
            ) from exc
        await self.db.refresh(rule)
        org_id = await self._org_id(app_id)
        await emit_event(
            db=self.db, org_id=org_id, event_category=EventCategory.ADMIN,
            event_type=EventType.RULE_CREATED, actor_id=actor_id, app_id=app_id,
            resource_type="rule", resource_id=rule.id, after={"name": rule.name},
        )
        return rule

    async def _validate_default_payload(
        self, *, template: str | None, set_json: list | None, table_id: str | None,
    ) -> None:
        """Reject made-up tokens and unknown target columns in a default rule.

        Unknown tokens used to be stored and then written into new rows as
        literal text (e.g. "{{current_user_email}}" before that alias existed).
        """
        unknown = list(find_unknown_tokens(template))
        if set_json is not None and not isinstance(set_json, list):
            raise ValidationError("`default_set_json` must be a list of {field, value} objects.")
        for entry in set_json or []:
            if not isinstance(entry, dict) or not str(entry.get("field") or "").strip():
                raise ValidationError("Each `default_set_json` entry needs a `field` and a `value`.")
            unknown += find_unknown_tokens(entry.get("value"))
        if unknown:
            raise PikeException(
                code="UNKNOWN_TOKEN",
                message=(
                    f"Unknown token {', '.join(dict.fromkeys(unknown))}. "
                    f"Valid tokens: {', '.join(KNOWN_TOKENS)}."
                ),
                status_code=422,
            )
        if table_id and set_json:
            rows = (await self.db.execute(
                text("SELECT id, name FROM fields WHERE table_id = :tid"), {"tid": table_id},
            )).fetchall()
            known = {r.name.lower() for r in rows} | {r.id for r in rows}
            missing = [
                str(e["field"]) for e in set_json
                if str(e["field"]).strip().lower() not in known and str(e["field"]).strip() not in known
            ]
            if missing:
                raise ValidationError(
                    f"`default_set_json` names column(s) not on this table: {', '.join(missing)}."
                )

    async def update_rule(
        self, rule_id: str, data: RuleUpdate, actor_id: str | None,
    ) -> Rule:
        rule = await self.get_rule(rule_id)
        before = {"name": rule.name, "predicate_sql": rule.predicate_sql}
        if data.kind is not None:
            _validate_kind(data.kind)
            rule.kind = data.kind
        if data.severity is not None:
            _validate_severity(data.severity)
            rule.severity = data.severity
        if data.predicate_sql is not None:
            # Validate only when non-empty; empty is allowed for default-kind.
            if data.predicate_sql.strip():
                _validate_predicate(data.predicate_sql)
            rule.predicate_sql = data.predicate_sql
        if (rule.kind == "default" or data.kind == "default") and (
            data.default_value_template is not None or data.default_set_json is not None
        ):
            await self._validate_default_payload(
                template=data.default_value_template,
                set_json=data.default_set_json,
                table_id=data.table_id if data.table_id is not None else rule.table_id,
            )
        if data.default_value_template is not None:
            template = data.default_value_template.strip()
            # '""' was the old Rules-page placeholder — it means "empty".
            rule.default_value_template = None if template in ("", '""') else data.default_value_template
        if data.predicate_json is not None:
            rule.predicate_json = data.predicate_json or None
        rule_cols = await self._column_names(data.table_id if data.table_id is not None else rule.table_id)
        if data.formula_expression is not None:
            _validate_formula_expressions(data.formula_expression, None, rule_cols)
            rule.formula_expression = data.formula_expression or None
        if data.condition_json is not None:
            rule.condition_json = data.condition_json or None
        if data.default_set_json is not None:
            rule.default_set_json = data.default_set_json or None
        if data.targets_json is not None:
            rule.targets_json = data.targets_json or None
        if data.formula_sql is not None:
            rule.formula_sql = data.formula_sql or None
        if data.formula_set_json is not None:
            _validate_formula_expressions(None, data.formula_set_json, rule_cols)
            rule.formula_set_json = data.formula_set_json or None
        if data.structured_predicate_json is not None:
            rule.structured_predicate_json = data.structured_predicate_json or None
        if data.folder is not None:
            rule.folder = data.folder or None
        if data.name is not None:
            rule.name = data.name.strip()
        if data.description is not None:
            rule.description = data.description
        if data.error_message_template is not None:
            rule.error_message_template = data.error_message_template
        if data.params_schema is not None:
            rule.params_schema = data.params_schema
        if data.table_id is not None:
            rule.table_id = data.table_id or None
        if data.view_id is not None:
            rule.view_id = data.view_id or None
        if data.view_param_column is not None:
            rule.view_param_column = data.view_param_column or None
        rule.updated_at = datetime.utcnow()
        await self.db.commit()
        await self.db.refresh(rule)
        org_id = await self._org_id(rule.app_id)
        await emit_event(
            db=self.db, org_id=org_id, event_category=EventCategory.ADMIN,
            event_type=EventType.RULE_UPDATED, actor_id=actor_id, app_id=rule.app_id,
            resource_type="rule", resource_id=rule.id,
            before=before, after={"name": rule.name},
        )
        return rule

    async def delete_rule(self, rule_id: str, actor_id: str | None) -> None:
        rule = await self.get_rule(rule_id)
        org_id = await self._org_id(rule.app_id)
        await self.db.delete(rule)
        await self.db.commit()
        await emit_event(
            db=self.db, org_id=org_id, event_category=EventCategory.ADMIN,
            event_type=EventType.RULE_DELETED, actor_id=actor_id, app_id=rule.app_id,
            resource_type="rule", resource_id=rule_id, before={"name": rule.name},
        )

    # ── Bindings ──────────────────────────────────────────────────────────

    async def list_bindings(self, scope: str, scope_id: str) -> list[RuleBinding]:
        _validate_scope(scope)
        return (await self.db.execute(
            select(RuleBinding)
            .where(RuleBinding.scope == scope, RuleBinding.scope_id == scope_id)
            .order_by(RuleBinding.sort_order, RuleBinding.created_at)
        )).scalars().all()

    async def create_binding(
        self, *, rule_id: str, scope: str, scope_id: str,
        params: dict | None, sort_order: int = 0,
        fire_on: str = "always", only_on_change: bool = False,
        disabled: bool = False, strict: bool = False,
    ) -> RuleBinding:
        """Attach a rule. `strict=True` (the AI builder) also checks that
        `scope_id` names something that exists; the REST API stays lenient
        because builders may bind before the target is saved."""
        _validate_scope(scope)
        if fire_on not in ("create", "update", "delete", "always"):
            raise ValidationError(
                "fire_on must be 'create', 'update', 'delete', or 'always'."
            )
        # Verify rule exists (and is in the same app — caller-enforced via
        # route-level permission check on app_id).
        rule = await self.get_rule(rule_id)
        if strict:
            await self._validate_scope_target(rule, scope, scope_id)
        # Idempotent attach: a rule bound to the same scope+scope_id more than
        # once would just run repeatedly on each load/save and clutter the
        # Column Rules list. If an identical binding already exists, return it
        # instead of inserting a duplicate (both the Formula Rule dropdown and
        # the Column Rules "Attach" funnel through here).
        existing = (await self.db.execute(
            select(RuleBinding).where(
                RuleBinding.rule_id == rule_id,
                RuleBinding.scope == scope,
                RuleBinding.scope_id == scope_id,
            ).limit(1)
        )).scalar_one_or_none()
        if existing is not None:
            return existing
        binding = RuleBinding(
            id=str(uuid.uuid4()),
            rule_id=rule_id,
            scope=scope,
            scope_id=scope_id,
            params=params,
            sort_order=sort_order,
            fire_on=fire_on,
            only_on_change=only_on_change,
            disabled=disabled,
            created_at=datetime.utcnow(),
            updated_at=datetime.utcnow(),
        )
        self.db.add(binding)
        await self.db.commit()
        await self.db.refresh(binding)
        return binding

    async def _validate_scope_target(self, rule: Rule, scope: str, scope_id: str) -> None:
        """A binding must point at something that exists — a binding to a
        made-up id (e.g. a column name where a form-field id was needed)
        silently never fires, which is how "my default rule does nothing"
        happens."""
        from app.models.form import FormField
        from app.models.table import Table
        from app.models.workflow import WorkflowStep
        from app.models.field import Field

        sid = (scope_id or "").strip()
        if not sid:
            raise ValidationError("`scope_id` is required.")
        if scope == "table":
            ok = await self.db.get(Table, sid) is not None
            what = "table id"
        elif scope == "form_field":
            ok = await self.db.get(FormField, sid) is not None
            what = "form field id (the form's field, not the table column)"
        elif scope == "workflow_step":
            ok = await self.db.get(WorkflowStep, sid) is not None
            what = "workflow step id"
        elif scope == "grid_column":
            q = select(Field.id).where(
                (Field.id == sid) | (func.lower(Field.name) == sid.lower())
            )
            if rule.table_id:
                q = q.where(Field.table_id == rule.table_id)
            ok = (await self.db.execute(q.limit(1))).first() is not None
            what = "field id or column name" + (" on the rule's table" if rule.table_id else "")
        else:
            return
        if not ok:
            raise ValidationError(f"Binding scope_id '{sid}' isn't a valid {what}.")

    async def delete_binding(self, binding_id: str) -> None:
        binding = await self.db.get(RuleBinding, binding_id)
        if not binding:
            raise NotFoundError(f"Binding {binding_id} not found")
        await self.db.delete(binding)
        await self.db.commit()

    async def list_rules_for_scope(
        self, scope: str, scope_id: str,
    ) -> list[tuple[RuleBinding, Rule]]:
        """Return (binding, rule) pairs for a single bound entity. Used by
        the form/grid/workflow runners to evaluate every applicable rule."""
        _validate_scope(scope)
        result = await self.db.execute(
            select(RuleBinding, Rule)
            .join(Rule, Rule.id == RuleBinding.rule_id)
            .where(RuleBinding.scope == scope, RuleBinding.scope_id == scope_id)
            .order_by(RuleBinding.sort_order, RuleBinding.created_at)
        )
        return [(b, r) for b, r in result.all()]

    # ── Evaluation ────────────────────────────────────────────────────────

    async def preview_rule(
        self, rule_id: str, record_id: str | None,
        record: dict | None, params_override: dict | None,
        structured_predicate_override: dict | None = None,
        predicate_sql_override: str | None = None,
    ) -> dict[str, Any]:
        """Run the rule once and return whether it would fail.

        If `record_id` is given, the row is loaded from the rule's scoped
        table. If only `record` is given, those values are used directly.
        Either way, `:param_name` placeholders missing from the override
        fall back to columns of the supplied row by matching name.

        The two `*_override` arguments let the rule editor test an in-memory
        predicate without first persisting it — UX-critical, otherwise users
        edit the condition tree, click Run Preview, and silently test the
        previously-saved version of the rule.

        Branches by predicate mode (override > saved):
          - `structured_predicate_json` present → evaluate the condition
            tree against the row in Python (mirrors what
            `_run_validation_binding` does at save time).
          - else if `predicate_sql` present → run the SQL.
          - else → no predicate set, treat as a pass.
        """
        rule = await self.get_rule(rule_id)

        scope_table: Table | None = None
        if rule.table_id:
            scope_table = await self.db.get(Table, rule.table_id)

        # Build the row context once — used by both the structured path
        # (predicate evaluated against row values) and the SQL path
        # (row values fill missing :param placeholders).
        row_values: dict[str, Any] = dict(record or {})
        if record_id and scope_table:
            row_values = await self._load_row(scope_table, record_id) or row_values

        effective_structured = (
            structured_predicate_override
            if structured_predicate_override is not None
            else getattr(rule, "structured_predicate_json", None)
        )
        # An override is SQL from the request body, so it gets the save-time
        # check too — it used to run unvalidated, DML included.
        if predicate_sql_override is not None and predicate_sql_override.strip():
            _validate_predicate(predicate_sql_override)
        effective_sql = (
            predicate_sql_override
            if predicate_sql_override is not None
            else rule.predicate_sql
        )

        # Default-kind rules don't have a predicate — they have a `when` gate
        # plus a value/assignment template. Preview shows whether the gate
        # would pass and what values the rule would write. Without this
        # branch, default-rule preview falls through to "no predicate set"
        # and always shows a meaningless green PASSES card.
        if getattr(rule, "kind", "") == "default":
            return await self._preview_default_rule(rule, row_values, actor_id=None)

        # Formula-kind rules compute derived values, not pass/fail. Preview
        # evaluates the formula expression(s) against the sample row and
        # reports the resolved value(s) plus any eval errors. Same UI shape
        # as default-rule preview — uses `would_write` to surface results.
        if getattr(rule, "kind", "") == "formula":
            # View-backed formula: run the linked view against the sample row
            # (filling its {} placeholder) and surface the scalar.
            if getattr(rule, "view_id", None):
                return await self._preview_view_formula(rule, row_values)
            return await self._preview_formula_rule(rule, row_values)

        # Structured predicate wins when populated — same contract as the
        # save-time runner. Without this branch the Preview button silently
        # short-circuits to "PASSES" for every rule built in the visual
        # condition-tree editor.
        if isinstance(effective_structured, dict) and effective_structured:
            from app.services.record_service import _structured_predicate_fails
            augmented = await self._augment_row_with_field_ids(rule.table_id, row_values)
            fails = _structured_predicate_fails(effective_structured, augmented)
            rendered = None
            if fails and rule.error_message_template:
                rendered = _render_message(
                    rule.error_message_template,
                    {**row_values, **(params_override or {})},
                    row_values,
                )
            # Build a field_id -> name map and resolve each clause's
            # field_id to its column + value so the user can see if the
            # UUID they picked actually points to the column they thought.
            field_map: dict[str, str] = {}
            if rule.table_id:
                from app.models.field import Field as _F
                fmap_rows = (await self.db.execute(
                    select(_F.id, _F.name).where(_F.table_id == rule.table_id)
                )).all()
                field_map = {fid: fname for fid, fname in fmap_rows}
            def _walk(node):
                if not isinstance(node, dict):
                    return []
                if "all" in node: return [r for c in (node.get("all") or []) for r in _walk(c)]
                if "any" in node: return [r for c in (node.get("any") or []) for r in _walk(c)]
                if "not" in node: return _walk(node.get("not"))
                # leaf clause
                fid = node.get("field_id") or node.get("field") or ""
                return [{
                    "field_id": fid,
                    "resolved_column": field_map.get(fid, "<not in table>"),
                    "operator": node.get("operator"),
                    "expected": node.get("value"),
                    "actual": augmented.get(fid),
                }]
            return {
                "fails": fails,
                "returned_rows": [],
                "rendered_message": rendered,
                "debug": {
                    "mode": "structured",
                    "predicate": effective_structured,
                    "row_values": row_values,
                    "field_id_to_name": field_map,
                    "clause_evaluations": _walk(effective_structured),
                    "table_id": rule.table_id,
                },
            }

        if not effective_sql or not effective_sql.strip():
            return {
                "fails": False, "returned_rows": [], "rendered_message": None,
                "debug": {
                    "mode": "none",
                    "reason": "No predicate set — neither structured_predicate_json nor predicate_sql is populated.",
                    "saved_has_structured": bool(getattr(rule, "structured_predicate_json", None)),
                    "saved_has_sql": bool(rule.predicate_sql and rule.predicate_sql.strip()),
                    "override_has_structured": structured_predicate_override is not None,
                    "override_has_sql": predicate_sql_override is not None,
                },
            }

        params: dict[str, Any] = {**row_values, **(params_override or {})}
        # Shallow-clone the rule so the SQL override doesn't mutate the
        # persistent ORM object (caller might still be editing).
        from types import SimpleNamespace
        rule_for_exec = SimpleNamespace(
            id=rule.id,
            predicate_sql=effective_sql,
            error_message_template=rule.error_message_template,
        )
        return await self._execute_predicate(
            rule=rule_for_exec, scope_table=scope_table, params=params, row=row_values,
        )

    async def _preview_default_rule(
        self, rule, row: dict[str, Any], actor_id: str | None,
    ) -> dict[str, Any]:
        """Preview a default-kind rule. Returns `would_fire` (after the
        `when` gate evaluates against the sample) and `would_write` (the
        field→value map the rule would produce). Mirrors the resolution
        logic in `_evaluate_column_rules` but without the "only fill if
        currently empty" gate — preview shows what the rule *would* write
        assuming the target columns were empty, since that's the question
        the author is asking.
        """
        from app.services.record_service import _evaluate_condition_tree

        augmented = await self._augment_row_with_field_ids(
            getattr(rule, "table_id", None), row,
        )
        cond = getattr(rule, "condition_json", None)
        if isinstance(cond, dict) and cond:
            if not _evaluate_condition_tree(cond, augmented):
                return {
                    "fails": False,
                    "rendered_message": None,
                    "returned_rows": [],
                    "would_fire": False,
                    "would_write": {},
                    "debug": {
                        "mode": "default",
                        "reason": "Condition (when clause) evaluated to false against the sample — rule would NOT fire.",
                        "condition": cond,
                        "row_values": row,
                    },
                }

        would_write: dict[str, Any] = {}
        multi = getattr(rule, "default_set_json", None)
        if isinstance(multi, list) and multi:
            for entry in multi:
                if not isinstance(entry, dict):
                    continue
                target_col = (entry.get("field") or "").strip()
                if not target_col:
                    continue
                value_template = str(entry.get("value", ""))
                would_write[target_col] = resolve_default_value(
                    value_template, record=row, actor_id=actor_id,
                )
        elif rule.default_value_template:
            # Legacy single-value path — fills the bound column. Without a
            # binding context (preview-time), we surface it under a synthetic
            # `<bound column>` key so the author still sees the resolved value.
            would_write["<bound column>"] = resolve_default_value(
                rule.default_value_template, record=row, actor_id=actor_id,
            )

        return {
            "fails": False,
            "rendered_message": None,
            "returned_rows": [],
            "would_fire": True,
            "would_write": would_write,
            "debug": {
                "mode": "default",
                "condition": cond,
                "row_values": row,
                "default_set_json": multi,
                "default_value_template": rule.default_value_template,
            },
        }

    async def _preview_view_formula(
        self, rule, row: dict[str, Any],
    ) -> dict[str, Any]:
        """Preview a view-backed formula rule: run the linked SQL View against
        the sample row (filling its `{}` placeholder from view_param_column and
        binding any :colon params), and surface the resulting scalar in
        `would_write` so the formula-preview UI shows the real value."""
        from app.models.view import View
        from app.services.view_service import ViewService

        view = await self.db.get(View, rule.view_id)
        if view is None:
            return {
                "fails": False, "error": "Linked SQL View not found.",
                "would_fire": False, "would_write": None,
            }
        value, err = await ViewService(self.db).run_record_scalar(
            view.sql_query, row, getattr(rule, "view_param_column", None),
        )
        label = getattr(rule, "view_param_column", None) or "value"
        return {
            "fails": False,
            "error": err,
            "would_fire": err is None,
            "would_write": ({label: value} if err is None else None),
            "debug": {"view": view.name, "param_column": getattr(rule, "view_param_column", None)},
        }

    async def _preview_formula_rule(
        self, rule, row: dict[str, Any],
    ) -> dict[str, Any]:
        """Preview a formula-kind rule. Evaluates the formula's expression(s)
        against the sample row and reports the resolved values (and any
        eval errors). Honors `condition_json` — if the gate is false the
        formula doesn't run and the preview reports that explicitly.

        Result shape matches the default-rule preview so the same `would_fire`
        + `would_write` UI block renders. Errors land in `debug.errors`.
        """
        from app.services.formula_service import evaluate_formula_verbose
        from app.services.record_service import _evaluate_condition_tree

        augmented = await self._augment_row_with_field_ids(
            getattr(rule, "table_id", None), row,
        )
        cond = getattr(rule, "condition_json", None)
        if isinstance(cond, dict) and cond:
            if not _evaluate_condition_tree(cond, augmented):
                return {
                    "fails": False, "rendered_message": None, "returned_rows": [],
                    "would_fire": False, "would_write": {},
                    "debug": {
                        "mode": "formula",
                        "reason": "Condition (when clause) evaluated to false — formula would NOT run.",
                        "condition": cond, "row_values": row,
                    },
                }

        would_write: dict[str, Any] = {}
        errors: dict[str, str] = {}

        # Multi-target path: formula_set_json wins when populated.
        set_json = getattr(rule, "formula_set_json", None)
        if isinstance(set_json, list) and set_json:
            for entry in set_json:
                if not isinstance(entry, dict):
                    continue
                fname = (entry.get("field") or "").strip()
                expr = (entry.get("expression") or "").strip()
                if not fname or not expr:
                    continue
                val, err = evaluate_formula_verbose(expr, row)
                if err is not None:
                    would_write[fname] = f"#ERROR: {err}"
                    errors[fname] = err
                else:
                    would_write[fname] = val
        elif rule.formula_expression:
            # Legacy single-expression path. The rule has no bound column at
            # preview time so we surface the value under `<bound column>`.
            val, err = evaluate_formula_verbose(rule.formula_expression, row)
            if err is not None:
                would_write["<bound column>"] = f"#ERROR: {err}"
                errors["<bound column>"] = err
            else:
                would_write["<bound column>"] = val

        return {
            "fails": False, "rendered_message": None, "returned_rows": [],
            "would_fire": True, "would_write": would_write,
            "debug": {
                "mode": "formula",
                "condition": cond, "row_values": row,
                "formula_set_json": set_json,
                "formula_expression": rule.formula_expression,
                "errors": errors or None,
            },
        }

    async def _augment_row_with_field_ids(
        self, table_id: str | None, row: dict[str, Any],
    ) -> dict[str, Any]:
        """Return a copy of `row` extended with field-UUID keys aliased to
        the matching column's value.

        Why: the structured-predicate editor (`ConditionTreeBuilder`) stores
        each clause's `field_id` as the field's UUID, but rows passed to the
        evaluator are keyed by column name. Without aliasing, every clause
        looks up `None` and most operators silently short-circuit to "passes",
        which manifests as "validation never catches anything." Aliasing
        keeps both lookups working — name *and* UUID — without changing the
        clause schema.
        """
        if not table_id:
            return row
        from app.models.field import Field as _F
        result = await self.db.execute(
            select(_F.id, _F.name).where(_F.table_id == table_id)
        )
        augmented = dict(row)
        # Case-insensitive lookup: rows in this codebase are sometimes
        # lower-cased and sometimes preserve original casing.
        lower_keyed = {k.lower(): v for k, v in row.items() if isinstance(k, str)}
        for fid, fname in result.all():
            if not isinstance(fname, str):
                continue
            v = lower_keyed.get(fname.lower())
            if v is not None or fname.lower() in lower_keyed:
                augmented[fid] = v
        return augmented

    async def evaluate_rule(
        self, rule: Rule, *, params: dict[str, Any], row: dict[str, Any] | None = None,
        scope_table: Table | None = None,
    ) -> dict[str, Any]:
        """Programmatic evaluator used by form/grid/workflow runners.

        Distinct from `preview_rule` (which is route-facing and loads its
        own scope table) so the runners can short-circuit when params
        haven't been gathered yet.
        """
        if scope_table is None and rule.table_id:
            scope_table = await self.db.get(Table, rule.table_id)
        return await self._execute_predicate(
            rule=rule, scope_table=scope_table, params=params, row=row or {},
        )

    # ── Internals ─────────────────────────────────────────────────────────

    async def _execute_predicate(
        self, *, rule: Rule, scope_table: Table | None,
        params: dict[str, Any], row: dict[str, Any],
    ) -> dict[str, Any]:
        sql_body = rule.predicate_sql
        # Substitute `{table}` with the physical table name. Predicates not
        # tied to a table can use bare table names directly.
        if "{table}" in sql_body:
            if not scope_table:
                return {
                    "fails": False, "returned_rows": [],
                    "rendered_message": None,
                    "error": "Predicate uses {table} but rule has no scope table set.",
                }
            physical = self._physical_table_ref(scope_table)
            sql_body = sql_body.replace("{table}", physical)

        # Extract :param_name placeholders; only bind those that actually
        # appear so SQLAlchemy doesn't complain about unused params.
        placeholders = set(re.findall(r":([a-zA-Z_][a-zA-Z0-9_]*)", sql_body))
        bind_values = {k: params.get(k) for k in placeholders}

        stmt = text(sql_body).bindparams(*[bindparam(k) for k in placeholders])
        try:
            result = await self.db.execute(stmt, bind_values)
            rows = [dict(r._mapping) for r in result.fetchall()]
        except SQLAlchemyError as exc:
            logger.warning("rule.evaluate failed", rule_id=rule.id, error=str(exc))
            return {
                "fails": False, "returned_rows": [],
                "rendered_message": None,
                "error": f"Predicate failed: {exc}",
            }

        fails = len(rows) > 0
        rendered = None
        if fails and rule.error_message_template:
            rendered = _render_message(rule.error_message_template, params, row)
        return {
            "fails": fails,
            "returned_rows": rows[:25],  # cap preview payload
            "rendered_message": rendered,
        }

    async def _load_row(self, table: Table, record_id: str) -> dict[str, Any] | None:
        physical = self._physical_table_ref(table)
        result = await self.db.execute(
            text(f"SELECT * FROM {physical} WHERE id = :rid").bindparams(bindparam("rid")),
            {"rid": record_id},
        )
        row = result.fetchone()
        return dict(row._mapping) if row else None

    @staticmethod
    def _physical_table_ref(table: Table) -> str:
        """Return a fully-qualified physical table reference for SQL.

        Mirrors the provisioning convention: tables created post-schema-
        change live in `app_<slug>_<shortid>.<table_slug>`; legacy tables
        live in `public.tbl_<id>`. We trust the values on the row.
        """
        schema = getattr(table, "physical_schema", None)
        physical_name = getattr(table, "physical_table_name", None) or f"tbl_{table.id}"
        if schema:
            return f"{schema}.{physical_name}"
        return physical_name

    async def _org_id(self, app_id: str) -> str:
        result = await self.db.execute(
            text("SELECT org_id FROM apps WHERE id = :id"), {"id": app_id},
        )
        row = result.fetchone()
        return row[0] if row else ""


# ── Param resolution helpers ─────────────────────────────────────────────────

def resolve_binding_params(
    binding: RuleBinding,
    *,
    context: dict[str, Any],
) -> dict[str, Any]:
    """Convert a binding's `params` mapping into concrete bind values.

    `context` is whatever the calling runner provides — typically the
    submission/edit/record dict. Each binding param can declare:
      - {"source": "form_field", "form_field_id": "...", "value_key": "..."}
      - {"source": "column",     "column": "..."}
      - {"source": "record",     "field": "..."}
      - {"source": "context",    "key": "..."}
      - {"source": "literal",    "value": ...}
    Unknown / missing → None (predicate sees NULL).
    """
    out: dict[str, Any] = {}
    for name, spec in (binding.params or {}).items():
        if not isinstance(spec, dict):
            out[name] = spec
            continue
        src = spec.get("source")
        if src == "form_field":
            key = spec.get("value_key") or spec.get("form_field_id")
            out[name] = context.get(key) if key else None
        elif src == "column":
            out[name] = context.get(spec.get("column"))
        elif src == "record":
            out[name] = context.get(spec.get("field"))
        elif src == "context":
            out[name] = context.get(spec.get("key"))
        elif src == "literal":
            out[name] = spec.get("value")
        else:
            out[name] = None
    return out


# ── Error message rendering ──────────────────────────────────────────────────

_MSG_PARAM_REF = re.compile(r"\{([a-zA-Z_][a-zA-Z0-9_]*)\}")
_MSG_ROW_REF = re.compile(r"\{row\.([a-zA-Z_][a-zA-Z0-9_]*)\}")


def _render_message(template: str, params: dict[str, Any], row: dict[str, Any]) -> str:
    """Substitute `{param}` and `{row.column}` references in the template."""
    def _row_sub(m: re.Match) -> str:
        return str(row.get(m.group(1), ""))
    rendered = _MSG_ROW_REF.sub(_row_sub, template)

    def _param_sub(m: re.Match) -> str:
        return str(params.get(m.group(1), ""))
    return _MSG_PARAM_REF.sub(_param_sub, rendered)


# ── Default-kind rule value resolver ─────────────────────────────────────────


def resolve_default_value(
    template: str,
    *,
    record: dict[str, Any],
    actor_id: str | None = None,
    actor: ActorContext | None = None,
    coerce_literals: bool = True,
) -> Any:
    """Resolve a default-kind rule's value template against the current record.

    Thin wrapper over `app.core.tokens.resolve_template` (see there for the token
    table). Literal `true`/`false`/`null`/numbers are typed by default so rule
    previews show what a column would receive; the record write pipeline passes
    ``coerce_literals=False`` and lets column coercion do the typing.
    """
    from app.core.tokens import resolve_template

    who = actor if actor is not None else (ActorContext(id=actor_id) if actor_id else None)
    return resolve_template(template, actor=who, record=record, coerce_literals=coerce_literals)
