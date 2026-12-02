"""create_views

Creates the views table for saved SQL views.

Revision ID: 032
Revises: 031
Create Date: 2024-01-01 00:00:32

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect as sa_inspect

revision: str = "032"
down_revision: Union[str, None] = "031"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _table_exists(bind, name: str) -> bool:
    return sa_inspect(bind).has_table(name)


def upgrade() -> None:
    if _table_exists(op.get_bind(), "views"):
        return
    op.create_table(
        "views",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "app_id",
            sa.String(36),
            sa.ForeignKey("apps.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("sql_query", sa.Text, nullable=False),
        sa.Column("created_at", sa.DateTime, nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime, nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_views_app_id", "views", ["app_id"])


def downgrade() -> None:
    op.drop_index("ix_views_app_id", table_name="views")
    op.drop_table("views")
