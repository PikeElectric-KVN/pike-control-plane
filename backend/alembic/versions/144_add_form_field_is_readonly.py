"""add is_readonly flag to form_fields

Per-form-field read-only toggle (PITAI-304). When set, the rendered form shows
the field as display-only (not editable) — independent of the table column's
own `is_readonly`, so the same column can be editable in one form and read-only
in another.

Revision ID: 144
Revises: 143
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "144"
down_revision: Union[str, None] = "143"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "form_fields",
        sa.Column("is_readonly", sa.Boolean, nullable=False, server_default=sa.false()),
    )
    # Drop the server default once existing rows are backfilled — keeps the ORM
    # model (no server_default) and the DB schema in sync.
    op.alter_column("form_fields", "is_readonly", server_default=None)


def downgrade() -> None:
    op.drop_column("form_fields", "is_readonly")
