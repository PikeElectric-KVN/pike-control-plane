"""seed_super_admins

Set is_super_admin = true for tleach@pike.com and kuddaraju@pike.com.

Revision ID: 039
Revises: 038
Create Date: 2026-04-17 00:00:00

"""
from typing import Sequence, Union

from alembic import op

revision: str = "039"
down_revision: Union[str, None] = "038"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_EMAILS = ("tleach@pike.com", "kuddaraju@pike.com")


def upgrade() -> None:
    for email in _EMAILS:
        op.execute(
            f"UPDATE users SET is_super_admin = true WHERE email = '{email}'"
        )


def downgrade() -> None:
    for email in _EMAILS:
        op.execute(
            f"UPDATE users SET is_super_admin = false WHERE email = '{email}'"
        )
