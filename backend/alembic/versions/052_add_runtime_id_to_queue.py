"""add runtime_id to workflow_queue"""
from typing import Union
import sqlalchemy as sa
from alembic import op
from sqlalchemy import inspect as sa_inspect

revision: str = "052"
down_revision: Union[str, None] = "051"


def upgrade() -> None:
    bind = op.get_bind()
    cols = [c["name"] for c in sa_inspect(bind).get_columns("workflow_queue")]
    if "runtime_id" not in cols:
        op.add_column("workflow_queue", sa.Column("runtime_id", sa.String(36), nullable=True))
        op.create_index("ix_workflow_queue_runtime_id", "workflow_queue", ["runtime_id"])


def downgrade() -> None:
    op.drop_index("ix_workflow_queue_runtime_id", "workflow_queue")
    op.drop_column("workflow_queue", "runtime_id")
