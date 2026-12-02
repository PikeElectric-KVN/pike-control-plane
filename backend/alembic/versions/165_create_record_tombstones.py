"""create record_tombstones table (deletion markers for incremental/offline sync)

Physical user tables use a hard DELETE, so a timestamp-based delta pull can't
detect removed rows. This append-only control-plane table records each record
deletion (table_id + record_id + deleted_at) so offline clients syncing
incrementally can drop the row from their cached corpus — without adding a
`deleted_at` column to every dynamically provisioned physical table.

Revision ID: 165
Revises: 164
Create Date: 2026-07-06
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "165"
down_revision = "164"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Idempotent: skip if a prior build already created it.
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if "record_tombstones" in insp.get_table_names():
        return
    op.create_table(
        "record_tombstones",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("table_id", sa.String(length=36), nullable=False),
        sa.Column("record_id", sa.String(length=36), nullable=False),
        sa.Column("deleted_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_record_tombstones_table_id", "record_tombstones", ["table_id"])
    op.create_index("ix_record_tombstones_deleted_at", "record_tombstones", ["deleted_at"])
    op.create_index(
        "ix_record_tombstones_table_deleted", "record_tombstones", ["table_id", "deleted_at"]
    )


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if "record_tombstones" not in insp.get_table_names():
        return
    indexes = {i["name"] for i in insp.get_indexes("record_tombstones")}
    for name in (
        "ix_record_tombstones_table_deleted",
        "ix_record_tombstones_deleted_at",
        "ix_record_tombstones_table_id",
    ):
        if name in indexes:
            op.drop_index(name, table_name="record_tombstones")
    op.drop_table("record_tombstones")
