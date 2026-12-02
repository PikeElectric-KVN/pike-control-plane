"""add lookup_id column to form_fields

Lets a form field override its rendering to a lookup-typed cell pointing at
a specific Lookup definition — mirrors the DataGrid column override pattern.
Without this column, "override field type to lookup" had nowhere to store
which lookup to attach.

Revision ID: 117
Revises: 116
Create Date: 2026-05-28
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "117"
down_revision = "116"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "form_fields",
        sa.Column("lookup_id", sa.String(36), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("form_fields", "lookup_id")
