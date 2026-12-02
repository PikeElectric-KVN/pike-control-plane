"""add name to workflow_triggers"""
from typing import Union
import sqlalchemy as sa
from alembic import op

revision: str = "060"
down_revision: Union[str, None] = "059"


def upgrade() -> None:
    op.add_column(
        "workflow_triggers",
        sa.Column("name", sa.String(255), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("workflow_triggers", "name")
