"""Platform settings — install-wide switches a super admin flips at runtime

First one: `publish_via_promotion_only`. On in QA / UAT / Prod, apps and data
models get new versions only by promotion, so "v3" means the same thing in
every environment.

Revision ID: 228
Revises: 227
Create Date: 2026-11-10
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "228"
down_revision = "227"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "platform_settings",
        sa.Column("key", sa.String(100), primary_key=True),
        sa.Column("value", sa.JSON, nullable=True),
        sa.Column("updated_by", sa.String(36), nullable=True),
        sa.Column("updated_at", sa.DateTime, nullable=False, server_default=sa.func.now()),
    )


def downgrade() -> None:
    op.drop_table("platform_settings")
