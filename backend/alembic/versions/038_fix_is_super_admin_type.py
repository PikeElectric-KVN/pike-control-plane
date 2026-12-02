"""fix_is_super_admin_type

Migration 037 used server_default="0" which caused PostgreSQL to store
is_super_admin as INTEGER instead of BOOLEAN. This migration converts it
to the correct type.

Revision ID: 038
Revises: 037
Create Date: 2026-04-16 00:00:00

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "038"
down_revision: Union[str, None] = "037"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute("ALTER TABLE users ALTER COLUMN is_super_admin DROP DEFAULT")
        op.execute(
            "ALTER TABLE users ALTER COLUMN is_super_admin TYPE BOOLEAN "
            "USING is_super_admin::BOOLEAN"
        )
        op.execute("ALTER TABLE users ALTER COLUMN is_super_admin SET DEFAULT false")


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute("ALTER TABLE users ALTER COLUMN is_super_admin DROP DEFAULT")
        op.execute(
            "ALTER TABLE users ALTER COLUMN is_super_admin TYPE INTEGER "
            "USING is_super_admin::INTEGER"
        )
        op.execute("ALTER TABLE users ALTER COLUMN is_super_admin SET DEFAULT 0")
