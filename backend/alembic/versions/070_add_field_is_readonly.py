"""add is_readonly flag to fields

Adds a user-controllable read-only flag for fields. When set, interactive
surfaces (table inline grid, form submit, child-table cells) must block edits
to this column; system/internal writes (workflows, imports) bypass the flag.

Revision ID: 070
Revises: 069
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "070"
down_revision: Union[str, None] = "069"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "fields",
        sa.Column("is_readonly", sa.Boolean, nullable=False, server_default=sa.false()),
    )
    # Drop the server default once existing rows are filled — keeps ORM and
    # schema in sync (model has no server_default).
    op.alter_column("fields", "is_readonly", server_default=None)


def downgrade() -> None:
    op.drop_column("fields", "is_readonly")
