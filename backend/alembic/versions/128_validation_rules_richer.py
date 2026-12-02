"""validation rule engine — structured predicate, binding triggers,
binding-level disable, rule grouping (folder)

Adds:

  rules.structured_predicate_json  JSON
    Visual / no-SQL alternative to predicate_sql. Extended condition tree
    (the visibility tree shape + numeric/string operators). Server-side
    evaluator runs it against the in-flight row. Preferred over
    predicate_sql when populated.

  rules.folder                     VARCHAR(120)
    Optional grouping key for the rules list — namespacing without a
    separate `folders` table.

  rule_bindings.fire_on            VARCHAR(16)   default 'always'
    'create' | 'update' | 'delete' | 'always'.
    Lets a binding scope its rule to specific record lifecycle events
    (e.g. "can't delete a customer with open orders" → fire_on='delete').

  rule_bindings.only_on_change     BOOLEAN       default FALSE
    When true and fire_on includes 'update', skips evaluation if the
    column's in-flight value matches the existing record value (no real
    change). Cuts noise on partial updates that touch a column without
    mutating it.

  rule_bindings.disabled           BOOLEAN       default FALSE
    Mute a binding without detaching it. Edits / debugging without
    losing the binding configuration.

Revision ID: 128
Revises: 127
Create Date: 2026-05-28
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "128"
down_revision = "127"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("rules", sa.Column("structured_predicate_json", sa.JSON(), nullable=True))
    op.add_column("rules", sa.Column("folder", sa.String(120), nullable=True))
    op.add_column(
        "rule_bindings",
        sa.Column("fire_on", sa.String(16), nullable=False, server_default="always"),
    )
    op.add_column(
        "rule_bindings",
        sa.Column("only_on_change", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.add_column(
        "rule_bindings",
        sa.Column("disabled", sa.Boolean(), nullable=False, server_default=sa.false()),
    )


def downgrade() -> None:
    op.drop_column("rule_bindings", "disabled")
    op.drop_column("rule_bindings", "only_on_change")
    op.drop_column("rule_bindings", "fire_on")
    op.drop_column("rules", "folder")
    op.drop_column("rules", "structured_predicate_json")
