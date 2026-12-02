"""add sequence_config to fields for auto-number column type

Stores the per-field config for `sequence` fields:
  { "prefix": "INV-", "start": 1000, "increment": 1 }

The actual counter is held in a real PostgreSQL SEQUENCE object named
`seq_field_{field_id}` so increments are atomic across concurrent inserts.
This column only holds the formatting/init config.

Revision ID: 072
Revises: 071
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "072"
down_revision: Union[str, None] = "071"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("fields", sa.Column("sequence_config", sa.JSON, nullable=True))


def downgrade() -> None:
    op.drop_column("fields", "sequence_config")
