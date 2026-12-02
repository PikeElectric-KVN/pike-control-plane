"""drop runtime_id from agents

Runtime selection moved off the Agent definition: it is now chosen per-run —
in the agent chat/test panel, on a workflow Agent node, or baked into an agent
page widget — and passed through the invoke request.
"""
from typing import Union
import sqlalchemy as sa
from alembic import op

revision: str = "147"
down_revision: Union[str, None] = "146"


def upgrade() -> None:
    op.drop_column("agents", "runtime_id")


def downgrade() -> None:
    op.add_column("agents", sa.Column("runtime_id", sa.String(36), nullable=True))
