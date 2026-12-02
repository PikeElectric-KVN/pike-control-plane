"""add result_format to fields for formula display formatting

Adds an optional `result_format` column. For formula fields this controls
how the computed value renders (currency, percent, number, etc.). For other
field types it's unused — display follows the field_type. Nullable on
purpose: NULL means "render as plain text" which is the prior default.

Revision ID: 071
Revises: 070
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "071"
down_revision: Union[str, None] = "070"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("fields", sa.Column("result_format", sa.String(32), nullable=True))


def downgrade() -> None:
    op.drop_column("fields", "result_format")
