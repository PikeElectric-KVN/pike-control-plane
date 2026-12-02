"""add custom-page columns to dashboards

Custom AI-built pages reuse the `dashboards` table. `page_kind` discriminates
"standard" (widget grid in `layout`) from "custom" (full HTML/CSS/JS stored in
`custom_content`, rendered in a sandboxed iframe). `published_custom_content`
mirrors the draft/published split that `published_layout` already provides.

Revision ID: 142
Revises: 141
Create Date: 2026-06-02
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "142"
down_revision = "141"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "dashboards",
        sa.Column("page_kind", sa.String(20), nullable=False, server_default="standard"),
    )
    op.add_column("dashboards", sa.Column("custom_content", sa.JSON(), nullable=True))
    op.add_column("dashboards", sa.Column("published_custom_content", sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column("dashboards", "published_custom_content")
    op.drop_column("dashboards", "custom_content")
    op.drop_column("dashboards", "page_kind")
