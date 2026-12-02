"""rules engine expressiveness — condition tree + multi-field default +
visibility targets + formula SQL escape hatch

Adds four columns to the `rules` table:

  - `condition_json`     — shared "when" gate (any/all tree) usable by
                            every kind. Visibility writes its predicate
                            here; defaults gate themselves on it.
  - `default_set_json`   — `[{field, value}, ...]` so a single default
                            rule can write multiple fields.
  - `targets_json`       — `[field_id, ...]` for visibility rules that
                            should hide/show fields other than the bound
                            one. Empty/null = legacy behavior (target =
                            bound field).
  - `formula_sql`        — escape hatch for formula rules that need
                            cross-table joins / aggregates that Pike's
                            simple formula syntax can't express.

Existing single-value defaults / single-triple visibility / formula
expressions continue to work — the new columns are all nullable and the
evaluators prefer them when populated.

Revision ID: 127
Revises: 126
Create Date: 2026-05-28
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "127"
down_revision = "126"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("rules", sa.Column("condition_json", sa.JSON(), nullable=True))
    op.add_column("rules", sa.Column("default_set_json", sa.JSON(), nullable=True))
    op.add_column("rules", sa.Column("targets_json", sa.JSON(), nullable=True))
    op.add_column("rules", sa.Column("formula_sql", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("rules", "formula_sql")
    op.drop_column("rules", "targets_json")
    op.drop_column("rules", "default_set_json")
    op.drop_column("rules", "condition_json")
