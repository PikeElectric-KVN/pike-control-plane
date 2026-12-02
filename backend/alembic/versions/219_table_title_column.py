"""Tables: title column for record names

`tables.display_field` — the column whose value names a record ("Acme Corp",
"INV-1042"), used for record-page titles, breadcrumbs and link labels. NULL =
pick automatically (a name/title column, else the first text column).

Revision ID: 219
Revises: 218
Create Date: 2026-11-06
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "219"
down_revision = "218"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("tables", sa.Column("display_field", sa.String(255), nullable=True))


def downgrade() -> None:
    op.drop_column("tables", "display_field")
