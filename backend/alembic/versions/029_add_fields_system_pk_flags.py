"""add_fields_system_pk_flags

Adds is_system and is_primary_key boolean flags to the fields table.
Adds is_system and is_primary_key boolean flags that were missing from earlier migrations.

Revision ID: 029
Revises: 028
Create Date: 2024-01-01 00:00:29

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect as sa_inspect

revision: str = "029"
down_revision: Union[str, None] = "028"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _column_exists(bind, table: str, column: str) -> bool:
    return column in [c["name"] for c in sa_inspect(bind).get_columns(table)]


def upgrade() -> None:
    bind = op.get_bind()
    if not _column_exists(bind, "fields", "is_system"):
        op.add_column("fields", sa.Column("is_system", sa.Boolean, nullable=False, server_default=sa.false()))
    if not _column_exists(bind, "fields", "is_primary_key"):
        op.add_column("fields", sa.Column("is_primary_key", sa.Boolean, nullable=False, server_default=sa.false()))


def downgrade() -> None:
    op.drop_column("fields", "is_primary_key")
    op.drop_column("fields", "is_system")
