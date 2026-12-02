"""add_is_super_admin_to_users

Adds is_super_admin boolean column to the users table for DB-managed
super admin assignment. The env-based SUPER_ADMIN_EMAILS list continues
to work alongside this column.

Revision ID: 037
Revises: 036
Create Date: 2026-04-16 00:00:00

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "037"
down_revision: Union[str, None] = "036"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("users", sa.Column("is_super_admin", sa.Boolean(), nullable=False, server_default=sa.false()))


def downgrade() -> None:
    op.drop_column("users", "is_super_admin")
