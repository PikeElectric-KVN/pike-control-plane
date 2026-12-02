"""add data_grid_attachments to forms; drop legacy child_sections data

Forms previously had inline-editable child rows ("child sections") for
managing related records on the same screen. The new model embeds proper
DataGrids per relationship instead — reusable, fully-featured grids that
the user manages independently.

Schema change:
  - ADD `data_grid_attachments JSON` column — list of
    `{ relationship_id, data_grid_id, label?, tab_index? }`.
  - NULL out the legacy `child_sections` column on all rows (per user
    request: clean slate). The column itself is kept for now to avoid
    breaking any code that references it before the cleanup PR.

Revision ID: 119
Revises: 118
Create Date: 2026-05-28
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "119"
down_revision = "118"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "forms",
        sa.Column("data_grid_attachments", sa.JSON(), nullable=True),
    )
    # Clean slate — drop existing child_sections rows. The column stays
    # for backwards-compat with any code still referencing it; a follow-up
    # cleanup PR can drop the column once nothing reads it.
    op.execute("UPDATE forms SET child_sections = NULL")


def downgrade() -> None:
    op.drop_column("forms", "data_grid_attachments")
