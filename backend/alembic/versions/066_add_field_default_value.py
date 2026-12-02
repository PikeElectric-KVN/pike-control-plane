"""add default_value to fields

Revision ID: 066
Revises: 065
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "066"
down_revision: Union[str, None] = "065"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "fields",
        sa.Column("default_value", sa.Text, nullable=True),
    )


def downgrade() -> None:
    op.drop_column("fields", "default_value")
