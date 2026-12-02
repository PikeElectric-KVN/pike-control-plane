"""add trigger_id to workflow_runs"""
from typing import Union
import sqlalchemy as sa
from alembic import op

revision: str = "059"
down_revision: Union[str, None] = "058"


def upgrade() -> None:
    op.add_column(
        "workflow_runs",
        sa.Column("trigger_id", sa.String(36), nullable=True, index=True),
    )


def downgrade() -> None:
    op.drop_column("workflow_runs", "trigger_id")
