"""trigger execution controls: concurrency policy, depends_on, queue workflow_id"""
from typing import Union
import sqlalchemy as sa
from alembic import op

revision: str = "056"
down_revision: Union[str, None] = "055"


def upgrade() -> None:
    # Trigger-level execution controls
    op.add_column("workflow_triggers", sa.Column("concurrency_policy", sa.String(20), nullable=False, server_default="allow"))
    op.add_column("workflow_triggers", sa.Column("depends_on_workflow_id", sa.String(36), nullable=True))

    # Link queue items to their workflow so concurrency checks are fast
    op.add_column("workflow_queue", sa.Column("workflow_id", sa.String(36), nullable=True, index=True))


def downgrade() -> None:
    op.drop_column("workflow_triggers", "concurrency_policy")
    op.drop_column("workflow_triggers", "depends_on_workflow_id")
    op.drop_column("workflow_queue", "workflow_id")
