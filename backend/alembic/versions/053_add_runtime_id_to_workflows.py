"""add runtime_id to workflows"""
from typing import Union
import sqlalchemy as sa
from alembic import op

revision: str = "053"
down_revision: Union[str, None] = "052"


def upgrade() -> None:
    op.add_column("workflows", sa.Column("runtime_id", sa.String(36), nullable=True))


def downgrade() -> None:
    op.drop_column("workflows", "runtime_id")
