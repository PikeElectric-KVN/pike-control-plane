from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field


class RuleCreate(BaseModel):
    name: str
    description: str | None = None
    kind: str = "validation"
    severity: str = "error"
    predicate_sql: str = ""
    default_value_template: str | None = None
    predicate_json: dict | None = None
    formula_expression: str | None = None
    condition_json: dict | None = None
    default_set_json: list | None = None
    targets_json: list | None = None
    formula_sql: str | None = None
    formula_set_json: list | None = None
    structured_predicate_json: dict | None = None
    folder: str | None = None
    error_message_template: str | None = None
    params_schema: dict | None = None
    table_id: str | None = None
    view_id: str | None = None
    view_param_column: str | None = None


class RuleUpdate(BaseModel):
    name: str | None = None
    description: str | None = None
    kind: str | None = None
    severity: str | None = None
    predicate_sql: str | None = None
    default_value_template: str | None = None
    predicate_json: dict | None = None
    formula_expression: str | None = None
    condition_json: dict | None = None
    default_set_json: list | None = None
    targets_json: list | None = None
    formula_sql: str | None = None
    formula_set_json: list | None = None
    structured_predicate_json: dict | None = None
    folder: str | None = None
    error_message_template: str | None = None
    params_schema: dict | None = None
    table_id: str | None = None
    view_id: str | None = None
    view_param_column: str | None = None


class RuleResponse(BaseModel):
    id: str
    app_id: str
    name: str
    description: str | None
    kind: str
    severity: str
    predicate_sql: str
    default_value_template: str | None
    predicate_json: dict | None
    formula_expression: str | None
    condition_json: dict | None
    default_set_json: list | None
    targets_json: list | None
    formula_sql: str | None
    formula_set_json: list | None
    structured_predicate_json: dict | None
    folder: str | None
    error_message_template: str | None
    params_schema: dict | None
    table_id: str | None
    view_id: str | None = None
    view_param_column: str | None = None
    created_at: datetime
    updated_at: datetime
    binding_count: int = 0

    class Config:
        from_attributes = True


class RulePreviewRequest(BaseModel):
    """Run a rule against a single record's values to see if it would fail.

    `record_id` is preferred (loads the row server-side, no spoofing). When
    a record_id isn't available (rule being authored, no row yet), the
    caller can pass an inline `record` dict that mirrors the row shape.
    `params` overrides specific :param_name bindings for the preview only.

    `structured_predicate_json` and `predicate_sql` are optional overrides
    for the rule editor's "test before save" path — they let the UI preview
    the in-memory predicate without persisting first. When omitted, the
    saved rule's predicate is used.
    """
    record_id: str | None = None
    record: dict | None = None
    params: dict | None = None
    structured_predicate_json: dict | None = None
    predicate_sql: str | None = None


class RulePreviewResponse(BaseModel):
    fails: bool
    rendered_message: str | None = None
    returned_rows: list[dict] = Field(default_factory=list)
    error: str | None = None
    # Diagnostic info shown to the rule author so they can see *why* the
    # preview said pass/fail — which mode, what the evaluator saw, etc.
    debug: dict | None = None
    # Default-kind preview output. `would_fire` reflects the condition_json
    # gate's result; `would_write` is the resolved field→value map the rule
    # would produce. Both null for non-default rules.
    would_fire: bool | None = None
    would_write: dict | None = None


class RuleBindingCreate(BaseModel):
    rule_id: str
    scope: str  # form_field | grid_column | workflow_step | table
    scope_id: str
    params: dict | None = None
    sort_order: int = 0
    fire_on: str = "always"  # create | update | delete | always
    only_on_change: bool = False
    disabled: bool = False


class RuleBindingUpdate(BaseModel):
    params: dict | None = None
    sort_order: int | None = None
    fire_on: str | None = None
    only_on_change: bool | None = None
    disabled: bool | None = None


class RuleBindingResponse(BaseModel):
    id: str
    rule_id: str
    rule_name: str
    rule_severity: str
    scope: str
    scope_id: str
    scope_label: str | None = None
    resource_id: str | None = None
    params: dict | None
    sort_order: int
    fire_on: str = "always"
    only_on_change: bool = False
    disabled: bool = False
    created_at: datetime

    class Config:
        from_attributes = True
