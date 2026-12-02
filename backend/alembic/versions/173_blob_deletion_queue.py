"""blob_deletion_queue — durable outbox for Azure blob deletes

Deleting a blob inline runs Azure I/O inside a still-uncommitted DB
transaction: a later rollback restores attachment rows whose bytes are gone,
and an Azure failure silently orphans the blob. Instead, every path that
deletes an attachments row now inserts a row here in the SAME transaction;
a background sweeper (blob_cleanup_service) deletes the blob after commit and
retries with backoff.

Storage config is snapshotted at enqueue time (backend_source +
encrypted_connection_string ciphertext + container) because the per-app
azure_blob integration row dies with the app on app delete — resolving lazily
would fall back to the wrong (platform) container.

Revision ID: 173
Revises: 172
Create Date: 2026-07-30
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "173"
down_revision = "172"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Idempotent: skip if a prior build already created it.
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if "blob_deletion_queue" in insp.get_table_names():
        return
    op.create_table(
        "blob_deletion_queue",
        sa.Column("id", sa.String(length=36), primary_key=True),
        # No FK — rows enqueued by an app delete must survive the apps CASCADE.
        sa.Column("app_id", sa.String(length=36), nullable=True),
        sa.Column("blob_key", sa.String(length=512), nullable=False),
        sa.Column("backend_source", sa.String(length=16), nullable=False, server_default="platform"),
        sa.Column("encrypted_connection_string", sa.Text(), nullable=True),
        sa.Column("container", sa.String(length=255), nullable=True),
        sa.Column("status", sa.String(length=16), nullable=False, server_default="pending"),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("next_attempt_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_blob_deletion_queue_app_id", "blob_deletion_queue", ["app_id"])
    op.create_index("ix_blob_deletion_queue_claim", "blob_deletion_queue", ["status", "next_attempt_at"])


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if "blob_deletion_queue" not in insp.get_table_names():
        return
    indexes = {i["name"] for i in insp.get_indexes("blob_deletion_queue")}
    for name in ("ix_blob_deletion_queue_claim", "ix_blob_deletion_queue_app_id"):
        if name in indexes:
            op.drop_index(name, table_name="blob_deletion_queue")
    op.drop_table("blob_deletion_queue")
