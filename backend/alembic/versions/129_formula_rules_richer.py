"""formula-kind rule improvements

Adds:

  rules.formula_set_json   JSON
    `[{field, expression}, ...]` — lets one formula-kind rule write
    multiple derived columns (e.g. `full_name`, `initials`, `display_id`
    all derived from `first_name` + `last_name`). Mirrors `default_set_json`
    for default-kind rules. When populated, takes precedence over the
    legacy single `formula_expression` field; the legacy field stays as
    the fallback the bound column uses if no set entries match it.

Revision ID: 129
Revises: 128
Create Date: 2026-05-29
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "129"
down_revision = "128"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("rules", sa.Column("formula_set_json", sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column("rules", "formula_set_json")
