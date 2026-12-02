"""add runtime_id to workflow_triggers"""
from typing import Union
import sqlalchemy as sa
from alembic import op

revision: str = "055"
down_revision: Union[str, None] = "054"


def upgrade() -> None:
    op.add_column("workflow_triggers", sa.Column("runtime_id", sa.String(36), nullable=True))


def downgrade() -> None:
    op.drop_column("workflow_triggers", "runtime_id")
