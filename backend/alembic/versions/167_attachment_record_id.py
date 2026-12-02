"""add record_id to attachments (per-row access control for files)

Table-level linkage (166) lets the file endpoints enforce table-scoped access.
This adds the owning record id so enforcement can go one level deeper: a file is
reachable only if the caller can see the SPECIFIC row it lives on, under their
role's row-level-security filter.

Stamped (first-link-wins) when a `pikeblob:` ref is first written into a record
cell. Nullable: legacy/unlinked rows fall back to table-level, then app-level.

Revision ID: 167
Revises: 166
Create Date: 2026-07-06
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "167"
down_revision = "166"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    cols = {c["name"] for c in insp.get_columns("attachments")}
    if "record_id" not in cols:
        op.add_column("attachments", sa.Column("record_id", sa.String(length=36), nullable=True))
    indexes = {i["name"] for i in insp.get_indexes("attachments")}
    if "ix_attachments_record_id" not in indexes:
        op.create_index("ix_attachments_record_id", "attachments", ["record_id"])


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    indexes = {i["name"] for i in insp.get_indexes("attachments")}
    if "ix_attachments_record_id" in indexes:
        op.drop_index("ix_attachments_record_id", table_name="attachments")
    cols = {c["name"] for c in insp.get_columns("attachments")}
    if "record_id" in cols:
        op.drop_column("attachments", "record_id")
