"""add_relationship_missing_columns

Adds to_field_id, fk_column_name, and junction_table_name to table_relationships.
These columns exist in the ORM model but were omitted from migration 010.

Revision ID: 030
Revises: 029
Create Date: 2024-01-01 00:00:30

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect as sa_inspect

revision: str = "030"
down_revision: Union[str, None] = "029"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _column_exists(bind, table: str, column: str) -> bool:
    return column in [c["name"] for c in sa_inspect(bind).get_columns(table)]


def upgrade() -> None:
    bind = op.get_bind()
    if not _column_exists(bind, "table_relationships", "to_field_id"):
        op.add_column("table_relationships", sa.Column("to_field_id", sa.String(36), nullable=True))
    if not _column_exists(bind, "table_relationships", "fk_column_name"):
        op.add_column("table_relationships", sa.Column("fk_column_name", sa.String(255), nullable=True))
    if not _column_exists(bind, "table_relationships", "junction_table_name"):
        op.add_column("table_relationships", sa.Column("junction_table_name", sa.String(255), nullable=True))


def downgrade() -> None:
    op.drop_column("table_relationships", "junction_table_name")
    op.drop_column("table_relationships", "fk_column_name")
    op.drop_column("table_relationships", "to_field_id")
