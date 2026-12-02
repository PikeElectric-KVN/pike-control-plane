"""add trigger_id to workflow_queue"""
from typing import Union
import sqlalchemy as sa
from alembic import op

revision: str = "061"
down_revision: Union[str, None] = "060"


def upgrade() -> None:
    op.add_column(
        "workflow_queue",
        sa.Column("trigger_id", sa.String(36), nullable=True, index=True),
    )


def downgrade() -> None:
    op.drop_column("workflow_queue", "trigger_id")
