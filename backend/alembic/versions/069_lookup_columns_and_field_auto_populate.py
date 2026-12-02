"""add columns metadata to lookups and auto_populate config to fields

Adds:
  - lookups.columns          (JSON, nullable) — column metadata for multi-column lookups
  - fields.auto_populate     (JSON, nullable) — per-lookup-field rules that copy
                                                 lookup row columns into other table fields

Revision ID: 069
Revises: 068
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "069"
down_revision: Union[str, None] = "068"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("lookups", sa.Column("columns", sa.JSON, nullable=True))
    op.add_column("fields", sa.Column("auto_populate", sa.JSON, nullable=True))


def downgrade() -> None:
    op.drop_column("fields", "auto_populate")
    op.drop_column("lookups", "columns")
