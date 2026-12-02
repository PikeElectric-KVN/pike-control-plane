"""add view_param_column to rules (column that fills a view's {} placeholder)

A view-backed rule can use a positional {} placeholder in its SQL; this column
records which record column fills it at evaluation/preview time. NULL = no
placeholder mapping.

Revision ID: 162
Revises: 161
Create Date: 2026-06-25
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "162"
down_revision = "161"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Idempotent: guard the DDL on the live schema so re-applying is a no-op.
    bind = op.get_bind()
    insp = sa.inspect(bind)
    columns = {c["name"] for c in insp.get_columns("rules")}
    if "view_param_column" not in columns:
        op.add_column(
            "rules",
            sa.Column("view_param_column", sa.String(length=255), nullable=True),
        )


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    columns = {c["name"] for c in insp.get_columns("rules")}
    if "view_param_column" in columns:
        op.drop_column("rules", "view_param_column")
