"""add save_mode column to data_grids

Adds the per-grid save behavior selector. Existing grids default to
"cell" — the historical behavior (each cell edit fires its own PATCH) —
so live grids keep working unchanged.

Revision ID: 116
Revises: 115
Create Date: 2026-05-28
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "116"
down_revision = "115"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "data_grids",
        sa.Column("save_mode", sa.String(16), nullable=False, server_default="cell"),
    )


def downgrade() -> None:
    op.drop_column("data_grids", "save_mode")
