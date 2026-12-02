"""add duration_ms to workflow_runs

Revision ID: 047
Revises: 046
Create Date: 2024-01-01 00:00:47

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy import inspect as sa_inspect

revision: str = "047"
down_revision: Union[str, None] = "046"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    cols = [c["name"] for c in sa_inspect(bind).get_columns("workflow_runs")]
    if "duration_ms" not in cols:
        op.add_column("workflow_runs", sa.Column("duration_ms", sa.Integer, nullable=True))


def downgrade() -> None:
    op.drop_column("workflow_runs", "duration_ms")
