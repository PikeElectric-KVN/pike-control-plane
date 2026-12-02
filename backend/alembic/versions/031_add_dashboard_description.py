"""add_dashboard_description

Adds description column to dashboards table.

Revision ID: 031
Revises: 030
Create Date: 2024-01-01 00:00:31

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect as sa_inspect

revision: str = "031"
down_revision: Union[str, None] = "030"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _column_exists(bind, table: str, column: str) -> bool:
    return column in [c["name"] for c in sa_inspect(bind).get_columns(table)]


def upgrade() -> None:
    bind = op.get_bind()
    if not _column_exists(bind, "dashboards", "description"):
        op.add_column("dashboards", sa.Column("description", sa.Text, nullable=True))


def downgrade() -> None:
    op.drop_column("dashboards", "description")
