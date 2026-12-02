"""add formula_expression column to rules (for formula kind)

Formula rules let an admin define a Pike formula expression once and then
bind it to a formula-type column on any table — the binding's rule
expression overrides the column's own `Field.formula` at evaluation time,
so the formula is reusable instead of duplicated per column.

Revision ID: 120
Revises: 119
Create Date: 2026-05-28
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "120"
down_revision = "119"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "rules",
        sa.Column("formula_expression", sa.Text(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("rules", "formula_expression")
