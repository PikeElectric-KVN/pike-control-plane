"""create data_grids table (Phase 2 of DataGrid feature)

A DataGrid pairs a Table with optional SavedView and adds per-grid column
overrides (label, type, width, hidden, linked form). Tables stay focused
on schema management; DataGrids become the data-management surface and
can be added as widgets on Pages.

Revision ID: 114
Revises: 113
Create Date: 2026-05-28
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "114"
down_revision = "113"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "data_grids",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("app_id", sa.String(36), sa.ForeignKey("apps.id", ondelete="CASCADE"), nullable=False),
        sa.Column("table_id", sa.String(36), sa.ForeignKey("tables.id", ondelete="CASCADE"), nullable=False),
        sa.Column("default_view_id", sa.String(36), sa.ForeignKey("table_saved_views.id", ondelete="SET NULL"), nullable=True),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("column_overrides", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("is_editable", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("app_id", "name", name="uq_data_grids_app_name"),
    )
    op.create_index("ix_data_grids_app_id", "data_grids", ["app_id"])
    op.create_index("ix_data_grids_table_id", "data_grids", ["table_id"])


def downgrade() -> None:
    op.drop_index("ix_data_grids_table_id", table_name="data_grids")
    op.drop_index("ix_data_grids_app_id", table_name="data_grids")
    op.drop_table("data_grids")
