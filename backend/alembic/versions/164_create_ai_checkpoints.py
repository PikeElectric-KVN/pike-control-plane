"""create ai_checkpoints table

Stores per-user, per-resource (dashboard/section) AI build checkpoints.
Each checkpoint captures {html, css, js} at a point in time with a label,
so users can restore previous states across sessions.

Revision ID: 164
Revises: 163
Create Date: 2026-07-01
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "164"
down_revision = "163"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if "ai_checkpoints" in insp.get_table_names():
        return
    op.create_table(
        "ai_checkpoints",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("app_id", sa.String(36), sa.ForeignKey("apps.id", ondelete="CASCADE"), nullable=False),
        sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("resource_type", sa.String(20), nullable=False),
        sa.Column("resource_id", sa.String(36), nullable=False),
        sa.Column("label", sa.String(255), nullable=False),
        sa.Column("content", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_ai_checkpoints_app_id", "ai_checkpoints", ["app_id"])
    op.create_index("ix_ai_checkpoints_user_id", "ai_checkpoints", ["user_id"])
    op.create_index("ix_ai_checkpoints_resource_id", "ai_checkpoints", ["resource_id"])


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if "ai_checkpoints" not in insp.get_table_names():
        return
    for idx in ["ix_ai_checkpoints_resource_id", "ix_ai_checkpoints_user_id", "ix_ai_checkpoints_app_id"]:
        indexes = {i["name"] for i in insp.get_indexes("ai_checkpoints")}
        if idx in indexes:
            op.drop_index(idx, table_name="ai_checkpoints")
    op.drop_table("ai_checkpoints")
