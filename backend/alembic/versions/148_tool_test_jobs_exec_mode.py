"""tool_test_jobs.exec_mode

Distinguishes how a runtime executes a claimed job:
  'tool'   – run code with `input`/`secrets`, return a `result` value.
  'python' – run a workflow Python step with `record`/`context` injected,
             return the mutated `record`/`context`.
"""
from typing import Union
import sqlalchemy as sa
from alembic import op

revision: str = "148"
down_revision: Union[str, None] = "147"


def upgrade() -> None:
    op.add_column("tool_test_jobs", sa.Column("exec_mode", sa.String(20), nullable=False, server_default="tool"))
    # Python-step jobs aren't tied to a tool, so tool_id must allow NULL.
    op.alter_column("tool_test_jobs", "tool_id", existing_type=sa.String(36), nullable=True)


def downgrade() -> None:
    op.alter_column("tool_test_jobs", "tool_id", existing_type=sa.String(36), nullable=False)
    op.drop_column("tool_test_jobs", "exec_mode")
