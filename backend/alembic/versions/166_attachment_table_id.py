"""add table_id to attachments (table-level access control for files)

Attachments were only scoped to an app, so the file endpoints could enforce no
more than app-wide `record:view`. Linking each attachment to the table whose
record cell references it lets the endpoints enforce table-level (and, at the
record layer, row-level) access — matching how record data is gated.

The column is nullable: it's stamped when a `pikeblob:` ref is written into a
record cell (uploads return a ref before any record exists), and legacy rows
stay NULL, falling back to the app-level check.

Revision ID: 166
Revises: 165
Create Date: 2026-07-06
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "166"
down_revision = "165"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    cols = {c["name"] for c in insp.get_columns("attachments")}
    if "table_id" not in cols:
        op.add_column("attachments", sa.Column("table_id", sa.String(length=36), nullable=True))
    indexes = {i["name"] for i in insp.get_indexes("attachments")}
    if "ix_attachments_table_id" not in indexes:
        op.create_index("ix_attachments_table_id", "attachments", ["table_id"])


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    indexes = {i["name"] for i in insp.get_indexes("attachments")}
    if "ix_attachments_table_id" in indexes:
        op.drop_index("ix_attachments_table_id", table_name="attachments")
    cols = {c["name"] for c in insp.get_columns("attachments")}
    if "table_id" in cols:
        op.drop_column("attachments", "table_id")
