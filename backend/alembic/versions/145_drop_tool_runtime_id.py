"""drop runtime_id from tools

Runtime selection moved off the Tool definition: a tool's runtime is now chosen
per-test (Test Tool panel) and per-node (Run Tool workflow node), not stored on
the tool.
"""
from typing import Union
import sqlalchemy as sa
from alembic import op

revision: str = "145"
down_revision: Union[str, None] = "144"


def upgrade() -> None:
    op.drop_column("tools", "runtime_id")


def downgrade() -> None:
    op.add_column("tools", sa.Column("runtime_id", sa.String(36), nullable=True))
