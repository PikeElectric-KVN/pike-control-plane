"""Rules engine REST routes — CRUD over rules + previewing.

Bindings are managed via the same routes (sub-resource) so a binding can
only be created/listed in the context of its rule's app. Cross-app
binding is not allowed.
"""
from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import get_current_user, get_db, require_app_config_access, require_app_member
from app.core.errors import ForbiddenError, NotFoundError, ValidationError
from app.models.app_membership import AppMembership
from app.models.user import User
from app.schemas.rule import (
    RuleBindingCreate,
    RuleBindingResponse,
    RuleBindingUpdate,
    RuleCreate,
    RulePreviewRequest,
    RulePreviewResponse,
    RuleResponse,
    RuleUpdate,
)
from app.services.permission_service import PermissionService
from app.services.rule_service import RuleService

router = APIRouter()


async def _rule_app_id(rule_id: str, db: AsyncSession) -> str:
    row = (await db.execute(
        text("SELECT app_id FROM rules WHERE id = :id"), {"id": rule_id},
    )).fetchone()
    return row[0] if row else ""


async def _require(perm: PermissionService, user_id: str, app_id: str, action: str) -> None:
    if not await perm.check_permission(user_id, app_id, "rule", action):
        raise ForbiddenError(f"You do not have '{action}' permission on rules")


def _rule_to_response(rule, binding_count: int) -> RuleResponse:
    return RuleResponse(
        id=rule.id,
        app_id=rule.app_id,
        name=rule.name,
        description=rule.description,
        kind=getattr(rule, "kind", "validation"),
        severity=rule.severity,
        predicate_sql=rule.predicate_sql or "",
        default_value_template=getattr(rule, "default_value_template", None),
        # getattr() so the response still works on older DB rows from
        # before migration 118 (where the column didn't exist).
        predicate_json=getattr(rule, "predicate_json", None),
        formula_expression=getattr(rule, "formula_expression", None),
        condition_json=getattr(rule, "condition_json", None),
        default_set_json=getattr(rule, "default_set_json", None),
        targets_json=getattr(rule, "targets_json", None),
        formula_sql=getattr(rule, "formula_sql", None),
        formula_set_json=getattr(rule, "formula_set_json", None),
        structured_predicate_json=getattr(rule, "structured_predicate_json", None),
        folder=getattr(rule, "folder", None),
        error_message_template=rule.error_message_template,
        params_schema=rule.params_schema,
        table_id=rule.table_id,
        view_id=getattr(rule, "view_id", None),
        view_param_column=getattr(rule, "view_param_column", None),
        created_at=rule.created_at,
        updated_at=rule.updated_at,
        binding_count=binding_count,
    )


# ── Rules ────────────────────────────────────────────────────────────────────

@router.get("/apps/{app_id}/rules", response_model=list[RuleResponse], tags=["rules"])
async def list_rules(
    app_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _: Annotated[AppMembership, Depends(require_app_member)],
):
    await _require(PermissionService(db), current_user.id, app_id, "view")
    pairs = await RuleService(db).list_rules(app_id)
    return [_rule_to_response(r, n) for r, n in pairs]


@router.post("/apps/{app_id}/rules", response_model=RuleResponse, status_code=201, tags=["rules"])
async def create_rule(
    app_id: str,
    data: RuleCreate,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _: Annotated[AppMembership, Depends(require_app_config_access)],
):
    await _require(PermissionService(db), current_user.id, app_id, "edit")
    rule = await RuleService(db).create_rule(app_id, data, actor_id=current_user.id)
    return _rule_to_response(rule, 0)


@router.get("/rules/{rule_id}", response_model=RuleResponse, tags=["rules"])
async def get_rule(
    rule_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
):
    service = RuleService(db)
    rule = await service.get_rule(rule_id)
    await _require(PermissionService(db), current_user.id, rule.app_id, "view")
    count = await service.binding_count(rule.id)
    return _rule_to_response(rule, count)


@router.put("/rules/{rule_id}", response_model=RuleResponse, tags=["rules"])
async def update_rule(
    rule_id: str,
    data: RuleUpdate,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
):
    app_id = await _rule_app_id(rule_id, db)
    if not app_id:
        raise NotFoundError(f"Rule {rule_id} not found")
    await _require(PermissionService(db), current_user.id, app_id, "edit")
    service = RuleService(db)
    rule = await service.update_rule(rule_id, data, actor_id=current_user.id)
    count = await service.binding_count(rule.id)
    return _rule_to_response(rule, count)


@router.delete("/rules/{rule_id}", status_code=204, tags=["rules"])
async def delete_rule(
    rule_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
):
    app_id = await _rule_app_id(rule_id, db)
    if not app_id:
        raise NotFoundError(f"Rule {rule_id} not found")
    await _require(PermissionService(db), current_user.id, app_id, "delete")
    await RuleService(db).delete_rule(rule_id, actor_id=current_user.id)


@router.post("/rules/{rule_id}/preview", response_model=RulePreviewResponse, tags=["rules"])
async def preview_rule(
    rule_id: str,
    data: RulePreviewRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
):
    app_id = await _rule_app_id(rule_id, db)
    if not app_id:
        raise NotFoundError(f"Rule {rule_id} not found")
    # Previewing the saved rule is reading it; previewing an override is
    # trying out an edit, and an edit's SQL is the caller's own.
    has_override = data.predicate_sql is not None or data.structured_predicate_json is not None
    await _require(PermissionService(db), current_user.id, app_id, "edit" if has_override else "view")
    result = await RuleService(db).preview_rule(
        rule_id,
        record_id=data.record_id,
        record=data.record,
        params_override=data.params,
        structured_predicate_override=data.structured_predicate_json,
        predicate_sql_override=data.predicate_sql,
    )
    return RulePreviewResponse(**result)


# ── Bindings ─────────────────────────────────────────────────────────────────

class BindingsForScopeQuery(BaseModel):
    scope: str
    scope_id: str


@router.get("/apps/{app_id}/rule-bindings", response_model=list[RuleBindingResponse], tags=["rules"])
async def list_bindings_for_scope(
    app_id: str,
    scope: str,
    scope_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _: Annotated[AppMembership, Depends(require_app_member)],
):
    """List rules bound to a specific entity (form_field id, grid column key,
    workflow step id, etc.). Used by the form/grid/workflow builders to
    render their "Rules" panel."""
    await _require(PermissionService(db), current_user.id, app_id, "view")
    service = RuleService(db)
    pairs = await service.list_rules_for_scope(scope, scope_id)
    return [
        RuleBindingResponse(
            id=b.id, rule_id=b.rule_id, rule_name=r.name, rule_severity=r.severity,
            scope=b.scope, scope_id=b.scope_id, params=b.params,
            sort_order=b.sort_order,
            fire_on=getattr(b, "fire_on", "always"),
            only_on_change=bool(getattr(b, "only_on_change", False)),
            disabled=bool(getattr(b, "disabled", False)),
            created_at=b.created_at,
        )
        for b, r in pairs
    ]


@router.get("/rules/{rule_id}/bindings", response_model=list[RuleBindingResponse], tags=["rules"])
async def list_bindings_for_rule(
    rule_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
):
    """Return all bindings for a rule with a resolved human-readable scope_label.

    Scopes resolved:
      form_field      → FormField.label or Field.name
      grid_column     → scope_id is the column name (used as-is)
      table           → Table.display_name or Table.name
      workflow_step   → WorkflowStep.name
    """
    app_id = await _rule_app_id(rule_id, db)
    if not app_id:
        raise NotFoundError(f"Rule {rule_id} not found")
    await _require(PermissionService(db), current_user.id, app_id, "view")

    bindings = (await db.execute(
        text("""
            SELECT rb.id, rb.rule_id, rb.scope, rb.scope_id,
                   rb.params, rb.sort_order,
                   COALESCE(rb.fire_on, 'always') AS fire_on,
                   rb.only_on_change, rb.disabled, rb.created_at,
                   r.name AS rule_name, r.severity AS rule_severity
            FROM rule_bindings rb
            JOIN rules r ON r.id = rb.rule_id
            WHERE rb.rule_id = :rule_id
            ORDER BY rb.sort_order, rb.created_at
        """),
        {"rule_id": rule_id},
    )).mappings().all()

    results = []
    for b in bindings:
        label: str | None = None
        resource_id: str | None = None
        scope = b["scope"]
        scope_id = b["scope_id"]

        if scope == "form_field":
            row = (await db.execute(
                text("""
                    SELECT COALESCE(ff.label, f.name, ff.field_id), ff.form_id
                    FROM form_fields ff
                    LEFT JOIN fields f ON f.id = ff.field_id
                    WHERE ff.id = :id
                """),
                {"id": scope_id},
            )).one_or_none()
            if row:
                label, resource_id = row[0], row[1]
            else:
                # scope_id is a column name — find a form via the rule's table_id
                label = scope_id
                row2 = (await db.execute(
                    text("""
                        SELECT f.id FROM forms f
                        WHERE f.table_id = (SELECT table_id FROM rules WHERE id = :rule_id)
                        LIMIT 1
                    """),
                    {"rule_id": b["rule_id"]},
                )).scalar_one_or_none()
                if row2:
                    resource_id = row2
        elif scope == "grid_column":
            # scope_id is the field name; find the data grid via the rule's table_id
            label = scope_id
            row = (await db.execute(
                text("""
                    SELECT dg.id FROM data_grids dg
                    WHERE dg.table_id = (SELECT table_id FROM rules WHERE id = :rule_id)
                    LIMIT 1
                """),
                {"rule_id": b["rule_id"]},
            )).scalar_one_or_none()
            if row:
                resource_id = row
        elif scope == "table":
            row = (await db.execute(
                text("SELECT COALESCE(display_name, name) FROM tables WHERE id = :id"),
                {"id": scope_id},
            )).scalar_one_or_none()
            if row:
                label = row
            resource_id = scope_id
        elif scope == "workflow_step":
            row = (await db.execute(
                text("SELECT ws.name, ws.workflow_id FROM workflow_steps ws WHERE ws.id = :id"),
                {"id": scope_id},
            )).one_or_none()
            if row:
                label, resource_id = row[0], row[1]

        results.append(RuleBindingResponse(
            id=b["id"],
            rule_id=b["rule_id"],
            rule_name=b["rule_name"],
            rule_severity=b["rule_severity"],
            scope=scope,
            scope_id=scope_id,
            scope_label=label,
            resource_id=resource_id,
            params=b["params"],
            sort_order=b["sort_order"],
            fire_on=b["fire_on"],
            only_on_change=bool(b["only_on_change"]),
            disabled=bool(b["disabled"]),
            created_at=b["created_at"],
        ))
    return results


@router.post("/apps/{app_id}/rule-bindings", response_model=RuleBindingResponse, status_code=201, tags=["rules"])
async def create_binding(
    app_id: str,
    data: RuleBindingCreate,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    _: Annotated[AppMembership, Depends(require_app_config_access)],
):
    await _require(PermissionService(db), current_user.id, app_id, "edit")
    # Verify the rule lives in this app — prevents cross-app binding.
    rule_app = await _rule_app_id(data.rule_id, db)
    if rule_app != app_id:
        raise ForbiddenError("Rule does not belong to this app.")
    service = RuleService(db)
    binding = await service.create_binding(
        rule_id=data.rule_id, scope=data.scope, scope_id=data.scope_id,
        params=data.params, sort_order=data.sort_order,
        fire_on=data.fire_on, only_on_change=data.only_on_change,
        disabled=data.disabled,
    )
    rule = await service.get_rule(binding.rule_id)
    return RuleBindingResponse(
        id=binding.id, rule_id=binding.rule_id,
        rule_name=rule.name, rule_severity=rule.severity,
        scope=binding.scope, scope_id=binding.scope_id,
        params=binding.params, sort_order=binding.sort_order,
        fire_on=getattr(binding, "fire_on", "always"),
        only_on_change=bool(getattr(binding, "only_on_change", False)),
        disabled=bool(getattr(binding, "disabled", False)),
        created_at=binding.created_at,
    )


@router.patch("/rule-bindings/{binding_id}", response_model=RuleBindingResponse, tags=["rules"])
async def update_binding(
    binding_id: str,
    data: RuleBindingUpdate,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> RuleBindingResponse:
    """Toggle per-binding flags (disabled / fire_on / only_on_change / params /
    sort_order) without detaching the rule. Useful for muting during
    debugging or scoping a rule to specific lifecycle events."""
    from app.models.rule import RuleBinding
    binding = await db.get(RuleBinding, binding_id)
    if not binding:
        raise NotFoundError(f"Binding {binding_id} not found")
    rule_app = await _rule_app_id(binding.rule_id, db)
    await _require(PermissionService(db), current_user.id, rule_app, "edit")
    if data.fire_on is not None:
        if data.fire_on not in ("create", "update", "delete", "always"):
            from app.core.errors import ValidationError as _VE
            raise _VE("fire_on must be 'create', 'update', 'delete', or 'always'.")
        binding.fire_on = data.fire_on
    if data.only_on_change is not None:
        binding.only_on_change = bool(data.only_on_change)
    if data.disabled is not None:
        binding.disabled = bool(data.disabled)
    if data.params is not None:
        binding.params = data.params
    if data.sort_order is not None:
        binding.sort_order = int(data.sort_order)
    await db.commit()
    await db.refresh(binding)
    rule = await RuleService(db).get_rule(binding.rule_id)
    return RuleBindingResponse(
        id=binding.id, rule_id=binding.rule_id,
        rule_name=rule.name, rule_severity=rule.severity,
        scope=binding.scope, scope_id=binding.scope_id,
        params=binding.params, sort_order=binding.sort_order,
        fire_on=binding.fire_on, only_on_change=binding.only_on_change,
        disabled=binding.disabled,
        created_at=binding.created_at,
    )


@router.delete("/rule-bindings/{binding_id}", status_code=204, tags=["rules"])
async def delete_binding(
    binding_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
):
    from app.models.rule import RuleBinding
    binding = await db.get(RuleBinding, binding_id)
    if not binding:
        raise NotFoundError(f"Binding {binding_id} not found")
    rule_app = await _rule_app_id(binding.rule_id, db)
    await _require(PermissionService(db), current_user.id, rule_app, "edit")
    await RuleService(db).delete_binding(binding_id)


@router.post("/rules/{rule_id}/violators", tags=["rules"])
async def list_rule_violators(
    rule_id: str,
    payload: dict,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> dict:
    """For validation-kind rules — run the predicate against every row in
    the scope table and return any that currently fail.

    Lets a user surface existing data problems BEFORE binding a rule to
    a live form / grid (otherwise the rule starts blocking saves on rows
    that were already bad before the rule existed).

    Body:
      { "table_name": "...", "limit": 200 }

    Returns:
      { "table_id": "...", "violator_count": N, "sampled": [{ id, ... }] }
    """
    from sqlalchemy import select as _select, text as _text
    from app.models.rule import Rule
    from app.models.table import Table as _TableModel
    from app.services.rule_service import RuleService
    from app.services.record_service import _structured_predicate_fails

    rule = (await db.execute(_select(Rule).where(Rule.id == rule_id))).scalar_one_or_none()
    if not rule:
        raise NotFoundError(f"Rule {rule_id} not found")
    await _require(PermissionService(db), current_user.id, rule.app_id, "view")
    if getattr(rule, "kind", "validation") != "validation":
        raise ValidationError("violators only meaningful for validation-kind rules.")

    table_name = (payload.get("table_name") or "").strip()
    limit = min(int(payload.get("limit") or 200), 1000)

    # Resolve the table — prefer the rule's scope table when a name wasn't
    # given (it usually is the right one).
    table_id = None
    if rule.table_id:
        table_id = rule.table_id
    if table_name:
        from app.models.app import App as _AppModel
        # Resolve by display name anywhere in the rule's org — every app in an
        # org can reference every table in it.
        joined = (await db.execute(
            _select(_TableModel).join(
                _AppModel, _AppModel.org_id == _TableModel.org_id,
            ).where(_AppModel.id == rule.app_id, _TableModel.name == table_name)
        )).scalar_one_or_none()
        if joined:
            table_id = joined.id
    if not table_id:
        raise ValidationError("Cannot resolve a table for the rule (set rule.table_id or pass `table_name`).")

    table = (await db.execute(_select(_TableModel).where(_TableModel.id == table_id))).scalar_one_or_none()
    if not table or not table.physical_table_name:
        raise NotFoundError("Physical table for rule not provisioned.")
    phys = table.physical_table_name

    # Pull every row (bounded) and run the predicate against each.
    rows = (await db.execute(_text(f"SELECT * FROM {phys} LIMIT :lim"), {"lim": limit + 1})).fetchall()
    capped = len(rows) > limit
    rows = rows[:limit]
    rule_service = RuleService(db)
    violators: list[dict] = []
    structured = getattr(rule, "structured_predicate_json", None)
    for r in rows:
        row_dict = {k.lower() if isinstance(k, str) else k: v for k, v in dict(r._mapping).items()}
        fails = False
        if isinstance(structured, dict):
            fails = _structured_predicate_fails(structured, row_dict)
        elif (rule.predicate_sql or "").strip():
            outcome = await rule_service.evaluate_rule(rule, params={}, row=row_dict)
            fails = bool(outcome.get("fails"))
        if fails:
            # Truncate to a useful subset — full row could be huge.
            preview = {
                k: ("…" if isinstance(v, str) and len(v) > 80 else v)
                for k, v in list(row_dict.items())[:12]
            }
            violators.append(preview)
    return {
        "table_id": table_id,
        "scanned": len(rows),
        "capped": capped,
        "violator_count": len(violators),
        "sampled": violators[:50],
    }


@router.get("/forms/{form_id}/visibility-rules", tags=["rules"])
async def get_form_visibility_rules(
    form_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
) -> dict[str, list[dict]]:
    """Return all visibility-kind rules bound to fields of the given form.

    Response shape: `{ form_field_id: [predicate_json, ...] }`. The frontend
    evaluates each predicate against the live form values; a field is shown
    when every bound rule passes (AND semantics, paired with the inline
    `FormField.visibility_condition` if also set).
    """
    from app.models.rule import Rule, RuleBinding
    from app.models.form import FormField as FormFieldModel
    from sqlalchemy import select

    # Confirm the caller can read this form (re-uses the form's app).
    form_row = (await db.execute(
        text("SELECT app_id FROM forms WHERE id = :id"), {"id": form_id}
    )).fetchone()
    if not form_row:
        raise NotFoundError(f"Form {form_id} not found")
    await _require(PermissionService(db), current_user.id, form_row[0], "view")

    # Get all form_field_ids for this form
    ff_ids = [r[0] for r in (await db.execute(
        select(FormFieldModel.id).where(FormFieldModel.form_id == form_id)
    )).all()]
    if not ff_ids:
        return {}

    # Pull all visibility-kind rule bindings for those form_fields, joined to
    # the rule so we can return the predicate + condition tree + targets inline
    # (single round-trip). Each entry is now a richer object that supports
    # both the legacy single-clause predicate_json and the new condition_json
    # tree + targets_json multi-field extras.
    rows = (await db.execute(
        select(
            RuleBinding.scope_id,
            Rule.predicate_json,
            Rule.condition_json,
            Rule.targets_json,
        )
        .join(Rule, Rule.id == RuleBinding.rule_id)
        .where(
            RuleBinding.scope == "form_field",
            RuleBinding.scope_id.in_(ff_ids),
            Rule.kind == "visibility",
        )
        .order_by(RuleBinding.sort_order)
    )).all()

    result: dict[str, list[dict]] = {}
    for ff_id, predicate, condition, targets in rows:
        entry: dict = {
            "predicate_json": predicate if isinstance(predicate, dict) else None,
            "condition_json": condition if isinstance(condition, dict) else None,
            "targets_json": targets if isinstance(targets, list) else None,
        }
        result.setdefault(ff_id, []).append(entry)
    return result


@router.get("/forms/{form_id}/default-rules", tags=["rules"])
async def get_form_default_rules(
    form_id: str,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[User, Depends(get_current_user)],
    detailed: bool = Query(
        False,
        description=(
            "Add `source` ('rule' | 'field'), `rule_id` and `condition_json` to each "
            "entry, and include field-level default values after rule entries."
        ),
    ),
) -> list[dict]:
    """Default values a new record created through this form will receive.

    Response shape: `[{ field, value }]` — column name → value template, in
    precedence order (the first entry for a column wins). It is computed by
    the same rule selection the server uses on insert
    (`RecordService._collect_default_rules`), so what the form pre-fills is
    what the server would write. The frontend resolves template tokens
    ({{current_user}}, {{today}}, ...) and fills create-mode fields that are
    still empty; the server fills anything the browser didn't.
    """
    from app.services.record_service import RecordService

    form_row = (await db.execute(
        text("SELECT app_id, table_id FROM forms WHERE id = :id"), {"id": form_id}
    )).fetchone()
    if not form_row:
        raise NotFoundError(f"Form {form_id} not found")
    await _require(PermissionService(db), current_user.id, form_row[0], "view")

    table_id = form_row[1]
    if not table_id:
        return []

    field_rows = (await db.execute(
        text("SELECT id, name, default_value FROM fields WHERE table_id = :tid"),
        {"tid": table_id},
    )).fetchall()
    name_by_id = {r.id: r.name for r in field_rows}

    rules = await RecordService(db, acting_app_id=form_row[0])._collect_default_rules(
        table_id, "create", form_id,
    )
    entries: list[dict] = []
    for rule, bound_col, _scope in rules:
        extra = (
            {"source": "rule", "rule_id": rule.id, "condition_json": rule.condition_json or None}
            if detailed else {}
        )
        multi = rule.default_set_json
        if isinstance(multi, list) and multi:
            for e in multi:
                if not isinstance(e, dict) or not e.get("field"):
                    continue
                field = name_by_id.get(str(e["field"]), str(e["field"]))
                entries.append({"field": field, "value": e.get("value", ""), **extra})
        elif rule.default_value_template and bound_col:
            entries.append({"field": bound_col, "value": rule.default_value_template, **extra})

    if detailed:
        for r in field_rows:
            if r.default_value not in (None, ""):
                entries.append({"field": r.name, "value": r.default_value, "source": "field"})
    return entries
