"""Rule + RuleBinding — the shared rules engine.

A `Rule` is a single SQL-based predicate (mirrors `TableValidationRule`'s
storage shape) that can be attached to any number of forms, grid columns,
or workflow branch steps via `RuleBinding`. The same rule fires
identically wherever it's bound, which is the whole point: one rule, many
contexts. The rule SQL uses `:param_name` placeholders; each binding
declares how those params are resolved from its context.
"""
from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy import JSON
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


# Severity levels surface as the error category in form/grid feedback.
# Workflow branches treat any non-pass evaluation as "false" regardless
# of severity — severity is purely a UI/UX hint there.
RULE_SEVERITIES = ("error", "warning", "info")

# Where a rule is bound. New scopes added in later phases land here so
# the migration runner can keep the CHECK constraint in sync.
RULE_SCOPES = ("form_field", "grid_column", "workflow_step", "table")

# Kinds of rules:
#   - "validation": predicate_sql returns 0 rows on PASS, rows on FAIL
#     (the original kind from the rules-engine launch).
#   - "default": supplies a value at write time when the bound field is
#     empty/missing. default_value_template holds the value, with support
#     for `{{record.col}}`, `{{user_id}}`, `{{now}}`, `{{today}}`, `{{uuid}}`
#     substitution (resolved when the rule fires).
#   - "visibility": evaluated client-side as the user types into a form;
#     hides or shows the bound field based on a structured JSON predicate
#     stored in `predicate_json` (same shape as the legacy inline
#     FormField.visibility_condition: {field_id, operator, value}). Can't
#     use SQL because it has to run in the browser on every keystroke.
#   - "formula": stores a Pike formula expression (same syntax as
#     `Field.formula`). When bound to a formula-type column, the rule's
#     expression overrides the column's own formula — so a calculation
#     defined once can be reused across many columns/tables.
RULE_KINDS = ("validation", "default", "visibility", "formula")


class Rule(Base):
    __tablename__ = "rules"
    __table_args__ = (
        UniqueConstraint("app_id", "name", name="uq_rules_app_name"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    app_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("apps.id", ondelete="CASCADE"),
        nullable=False, index=True,
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    # "validation" | "default" — see RULE_KINDS.
    kind: Mapped[str] = mapped_column(String(16), nullable=False, default="validation")
    # "error" | "warning" | "info" — see RULE_SEVERITIES. Only meaningful for
    # validation-kind rules; defaults always fire silently.
    severity: Mapped[str] = mapped_column(String(16), nullable=False, default="error")
    # SQL fragment that returns 0 rows on PASS and 1+ rows on FAIL. Uses
    # `:param_name` placeholders bound at evaluation time and may reference
    # `{table}` (substituted with the physical table name for the scope table).
    # Empty for default-kind rules (they don't run SQL).
    predicate_sql: Mapped[str] = mapped_column(Text, nullable=False, default="")
    # For default-kind rules: the value (or expression) to write when the
    # bound field is empty/missing. Supports {{record.col}}, {{user_id}},
    # {{now}}, {{today}}, {{uuid}} tokens resolved at write time. Plain
    # strings without `{{...}}` are written verbatim. NULL for validation
    # rules.
    default_value_template: Mapped[str | None] = mapped_column(Text, nullable=True)
    # For visibility-kind rules: a structured predicate evaluated in the
    # browser. Same shape as the legacy inline FormField.visibility_condition:
    #   {"field_id": "<uuid>", "operator": "eq|neq|not_empty|empty", "value": "..."}
    # NULL for other kinds.
    predicate_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # For formula-kind rules: a Pike formula expression (same syntax as
    # Field.formula, e.g. `{first_name} + " " + {last_name}`). NULL for
    # other kinds.
    formula_expression: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Shared "when" gate usable by every kind. Tree shape:
    #   {"all": [Clause...]} | {"any": [Clause...]} | {"not": Tree}
    # Clause = {"field_id": "<uuid>", "operator": "...", "value": "..."}.
    # Visibility kind authors its predicate here when present (preferred
    # over predicate_json). Default kind gates itself on this. NULL = no
    # gate (kind runs unconditionally).
    condition_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # For default-kind rules: list of `{field, value}` to write in a
    # single rule firing — lets one default rule populate several columns.
    # NULL = fall back to default_value_template (single-field, legacy).
    default_set_json: Mapped[list | None] = mapped_column(JSON, nullable=True)
    # For visibility-kind rules: list of field ids the action applies to.
    # NULL/empty = legacy behavior (action targets the binding's bound
    # field). Lets one rule hide/show multiple fields at once.
    targets_json: Mapped[list | None] = mapped_column(JSON, nullable=True)
    # For formula-kind rules: an escape hatch for complex formulas that
    # Pike's simple `{col} + {col}` syntax can't express — a SELECT that
    # returns one scalar per row. Evaluated alongside the column's read
    # path. Preferred over formula_expression when populated.
    formula_sql: Mapped[str | None] = mapped_column(Text, nullable=True)
    # For formula-kind rules: list of `{field, expression}` to compute in
    # a single rule firing — lets one formula rule populate multiple
    # derived columns (e.g. `full_name`, `initials`, `display_id`).
    # NULL = fall back to formula_expression (single-field, legacy).
    formula_set_json: Mapped[list | None] = mapped_column(JSON, nullable=True)
    # No-SQL alternative to predicate_sql for validation-kind rules. An
    # extended condition tree (same shape as condition_json, with extra
    # comparison operators gt/lt/gte/lte/contains/regex). Evaluated in
    # Python against the in-flight row — no SQL needed. Preferred over
    # predicate_sql when populated.
    structured_predicate_json: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # Optional grouping key for the Rules list UI ("Customers" / "Billing").
    # Plain string; no separate folders table.
    folder: Mapped[str | None] = mapped_column(String(120), nullable=True)
    # Human-facing error template — supports `{param}` substitution at render
    # time using the same params the predicate sees, plus `{row.<col>}` to
    # show offending row values.
    error_message_template: Mapped[str | None] = mapped_column(Text, nullable=True)
    # JSON schema of `:param_name → {type, description, required}`. Used by
    # the binding editor to autocomplete which params still need mappings.
    params_schema: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # Optional: scopes the rule to a specific table. Used for builder
    # autocomplete (which columns the rule can reference) and preview
    # (which records to sample). NULL = unscoped/library rule.
    table_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("tables.id", ondelete="SET NULL"),
        nullable=True, index=True,
    )
    # Optional link to a reusable SQL View (the `views` table). When set, the
    # rule sources its SQL from the view's `sql_query` instead of the inline
    # predicate_sql / formula_sql. NULL = inline SQL / expression (legacy).
    view_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("views.id", ondelete="SET NULL"),
        nullable=True, index=True,
    )
    # When the linked view's SQL uses a positional `{}` placeholder, this is the
    # record column whose value fills it at evaluation/preview time. NULL = none.
    view_param_column: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow,
    )


class RuleBinding(Base):
    __tablename__ = "rule_bindings"
    __table_args__ = (
        Index("ix_rule_bindings_scope_lookup", "scope", "scope_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    rule_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("rules.id", ondelete="CASCADE"),
        nullable=False, index=True,
    )
    # "form_field" | "grid_column" | "workflow_step" | "table" — RULE_SCOPES.
    scope: Mapped[str] = mapped_column(String(32), nullable=False)
    # Polymorphic — the form_field/grid_column/workflow_step row id. Not a
    # foreign key because it points at one of several tables.
    scope_id: Mapped[str] = mapped_column(String(36), nullable=False)
    # Maps the rule's `:param_name` placeholders to context expressions.
    # Schema by scope:
    #   form_field    → {"field": {"source": "form_field", "form_field_id": "..."}}
    #   grid_column   → {"field": {"source": "column", "column": "qty"}}
    #   workflow_step → {"field": {"source": "record", "field": "qty"}} or
    #                   {"field": {"source": "context", "key": "..."}}
    # Resolver lives in app.services.rule_service.resolve_params(...).
    params: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # Per-binding sort order — controls evaluation order on a single field
    # or column when multiple rules apply.
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # Lifecycle gate — 'create' | 'update' | 'delete' | 'always'.
    # Lets a binding scope its rule to a subset of record events. Defaults
    # to 'always' so existing bindings keep firing on create + update.
    fire_on: Mapped[str] = mapped_column(String(16), nullable=False, default="always")
    # When true (and fire_on includes 'update'), skip evaluation when the
    # column's in-flight value equals the existing record's stored value
    # — cuts redundant evaluations on partial updates that touch but
    # don't actually change a column.
    only_on_change: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    # Mute the binding without detaching it. Useful for debugging /
    # iterating without losing the binding configuration.
    disabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, default=datetime.utcnow, onupdate=datetime.utcnow,
    )
