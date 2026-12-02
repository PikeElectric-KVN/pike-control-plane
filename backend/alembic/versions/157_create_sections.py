"""create sections table (reusable AI-built UI blocks)

A Section is the reusable, embeddable form of a custom (AI-built) page: its
content holds {html, css, js, ai_prompt, chat_history} and is rendered in a
sandboxed iframe with the Pike SDK, exactly like a custom Dashboard page. Pages
embed a Section via the `section` widget type.

Revision ID: 157
Revises: 156
Create Date: 2026-06-24
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "157"
down_revision = "156"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Idempotent: skip if a prior build already created it.
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if "sections" in insp.get_table_names():
        return
    op.create_table(
        "sections",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column("app_id", sa.String(length=36), sa.ForeignKey("apps.id", ondelete="CASCADE"), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("content", sa.JSON(), nullable=True),
        sa.Column("published_content", sa.JSON(), nullable=True),
        sa.Column("display_order", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_sections_app_id", "sections", ["app_id"])


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    if "sections" not in insp.get_table_names():
        return
    indexes = {i["name"] for i in insp.get_indexes("sections")}
    if "ix_sections_app_id" in indexes:
        op.drop_index("ix_sections_app_id", table_name="sections")
    op.drop_table("sections")
