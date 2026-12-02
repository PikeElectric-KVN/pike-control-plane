"""add label to fields

Revision ID: 049
Revises: 048
Create Date: 2024-01-01 00:00:49

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy import inspect as sa_inspect

revision: str = "049"
down_revision: Union[str, None] = "048"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    cols = [c["name"] for c in sa_inspect(bind).get_columns("fields")]
    if "label" not in cols:
        op.add_column("fields", sa.Column("label", sa.String(255), nullable=True))


def downgrade() -> None:
    op.drop_column("fields", "label")
