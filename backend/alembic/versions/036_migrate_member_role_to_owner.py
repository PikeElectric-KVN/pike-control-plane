"""migrate_member_role_to_owner

Convert all existing 'member' org roles to 'owner' (Contributor).
The 'member' (Viewer) role is being removed; only 'owner' (Contributor)
and 'admin' remain.

Revision ID: 036
Revises: 035
Create Date: 2026-04-16 00:00:00

"""
from typing import Sequence, Union

from alembic import op

revision: str = "036"
down_revision: Union[str, None] = "035"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("UPDATE org_memberships SET role = 'owner' WHERE role = 'member'")


def downgrade() -> None:
    # No way to recover the original distinction — downgrade is a no-op.
    pass
