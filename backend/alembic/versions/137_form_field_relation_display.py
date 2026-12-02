"""add form_fields.relation_display_field

Per-form choice of which parent column a relation/Table-Link field shows in its
picker/label (mirrors the DataGrid column override's relation_display_field).
NULL = the first non-system parent field (auto default).

Revision ID: 137
Revises: 136
Create Date: 2026-06-01
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "137"
down_revision = "136"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "form_fields",
        sa.Column("relation_display_field", sa.String(length=255), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("form_fields", "relation_display_field")
