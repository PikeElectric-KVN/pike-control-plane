"""attachments table, fields.attachment_storage, azure_blob integration type

Blob-backed file/SVG storage: a metadata table for uploaded blobs, a per-column
storage-mode flag, and the `azure_blob` integration type (connection string +
container) for app-level Azure credentials.

Revision ID: 143
Revises: 142
Create Date: 2026-06-02
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "143"
down_revision = "142"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # 1. Allow the azure_blob integration type.
    op.drop_constraint("ck_app_integrations_type", "app_integrations", type_="check")
    op.create_check_constraint(
        "ck_app_integrations_type",
        "app_integrations",
        "integration_type IN ('sendgrid', 'anthropic', 'openai', 'azure_blob')",
    )

    # 2. Per-column storage mode (null = embedded).
    op.add_column("fields", sa.Column("attachment_storage", sa.String(20), nullable=True))

    # 3. Attachment metadata table.
    op.create_table(
        "attachments",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("app_id", sa.String(36), sa.ForeignKey("apps.id", ondelete="CASCADE"), nullable=False),
        sa.Column("blob_key", sa.String(512), nullable=False),
        sa.Column("filename", sa.String(255), nullable=False),
        sa.Column("content_type", sa.String(128), nullable=False),
        sa.Column("size", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("is_svg", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("created_by", sa.String(36), sa.ForeignKey("users.id", ondelete="SET NULL"), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_attachments_app_id", "attachments", ["app_id"])


def downgrade() -> None:
    op.drop_index("ix_attachments_app_id", table_name="attachments")
    op.drop_table("attachments")
    op.drop_column("fields", "attachment_storage")
    op.drop_constraint("ck_app_integrations_type", "app_integrations", type_="check")
    op.create_check_constraint(
        "ck_app_integrations_type",
        "app_integrations",
        "integration_type IN ('sendgrid', 'anthropic', 'openai')",
    )
