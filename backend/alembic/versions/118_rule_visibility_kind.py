"""add predicate_json column to rules (for visibility kind)

Visibility rules are evaluated client-side as the user types into a form,
so they can't use predicate_sql (which only runs server-side at submit
time). A new `predicate_json` JSON column holds a structured condition
of the same shape as the legacy inline `FormField.visibility_condition`:

    {"field_id": "<uuid>", "operator": "eq|neq|not_empty|empty", "value": "..."}

The `kind` column already accepts free strings — no CHECK constraint to
update. Validation rules continue to use predicate_sql; default rules
continue to use default_value_template; visibility rules use this new
column.

Revision ID: 118
Revises: 117
Create Date: 2026-05-28
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "118"
down_revision = "117"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "rules",
        sa.Column("predicate_json", sa.JSON(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("rules", "predicate_json")
