"""add timeout_minutes to workflow_triggers"""
from typing import Union
import sqlalchemy as sa
from alembic import op

revision: str = "057"
down_revision: Union[str, None] = "056"


def upgrade() -> None:
    op.add_column(
        "workflow_triggers",
        sa.Column("timeout_minutes", sa.Integer(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("workflow_triggers", "timeout_minutes")
