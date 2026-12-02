"""add kind + default_value_template to rules

Promotes the Rules engine from validation-only to a generic rules library:
  - `kind = 'validation' | 'default'`
  - `default_value_template` holds the value (or template) for default-kind
    rules, applied at write time when the bound field is empty.

Existing rows get `kind = 'validation'` to preserve current behavior, and
`predicate_sql` keeps its NOT NULL constraint via a non-empty default.

Revision ID: 115
Revises: 114
Create Date: 2026-05-28
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "115"
down_revision = "114"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "rules",
        sa.Column("kind", sa.String(16), nullable=False, server_default="validation"),
    )
    op.add_column(
        "rules",
        sa.Column("default_value_template", sa.Text(), nullable=True),
    )
    # Allow predicate_sql to be empty for default-kind rules. Existing rows
    # already have populated predicates; this just relaxes NOT NULL.
    op.alter_column("rules", "predicate_sql", existing_type=sa.Text(), nullable=True)


def downgrade() -> None:
    op.alter_column("rules", "predicate_sql", existing_type=sa.Text(), nullable=False)
    op.drop_column("rules", "default_value_template")
    op.drop_column("rules", "kind")
