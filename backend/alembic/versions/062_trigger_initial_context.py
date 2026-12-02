"""add initial_context to workflow_triggers"""
from typing import Union
import sqlalchemy as sa
from alembic import op

revision: str = "062"
down_revision: Union[str, None] = "061"


def upgrade() -> None:
    op.add_column(
        "workflow_triggers",
        sa.Column("initial_context", sa.JSON(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("workflow_triggers", "initial_context")
