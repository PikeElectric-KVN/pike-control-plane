"""add view_id to rules (link a rule to a saved SQL View)

A rule can reference a reusable SQL View (the `views` table) instead of inline
SQL. Phase 1 stores the link + powers the Rules editor preview; per-row
evaluation of the view SQL lands in a later phase. Existing rules keep
view_id = NULL (inline SQL / expression unchanged).

Revision ID: 160
Revises: 159
Create Date: 2026-06-25
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "160"
down_revision = "159"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Idempotent: guard each DDL on the live schema so re-applying is a no-op.
    bind = op.get_bind()
    insp = sa.inspect(bind)
    columns = {c["name"] for c in insp.get_columns("rules")}
    if "view_id" not in columns:
        op.add_column(
            "rules",
            sa.Column("view_id", sa.String(length=36), nullable=True),
        )
    fks = {fk.get("name") for fk in insp.get_foreign_keys("rules")}
    if "fk_rules_view_id_views" not in fks:
        op.create_foreign_key(
            "fk_rules_view_id_views",
            "rules",
            "views",
            ["view_id"],
            ["id"],
            ondelete="SET NULL",
        )
    indexes = {i["name"] for i in insp.get_indexes("rules")}
    if "ix_rules_view_id" not in indexes:
        op.create_index("ix_rules_view_id", "rules", ["view_id"])


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    indexes = {i["name"] for i in insp.get_indexes("rules")}
    if "ix_rules_view_id" in indexes:
        op.drop_index("ix_rules_view_id", table_name="rules")
    fks = {fk.get("name") for fk in insp.get_foreign_keys("rules")}
    if "fk_rules_view_id_views" in fks:
        op.drop_constraint("fk_rules_view_id_views", "rules", type_="foreignkey")
    columns = {c["name"] for c in insp.get_columns("rules")}
    if "view_id" in columns:
        op.drop_column("rules", "view_id")
