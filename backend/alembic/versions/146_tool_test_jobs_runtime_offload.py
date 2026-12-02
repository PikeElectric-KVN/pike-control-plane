"""tool_test_jobs: purpose + workflow-resume columns

Lets the tool-test queue carry workflow (Run Tool node offload) and agent
(user-tool call) jobs in addition to interactive tests, plus the snapshot
needed to resume a suspended workflow run when the result comes back.
"""
from typing import Union
import sqlalchemy as sa
from alembic import op

revision: str = "146"
down_revision: Union[str, None] = "145"


def upgrade() -> None:
    op.add_column("tool_test_jobs", sa.Column("purpose", sa.String(20), nullable=False, server_default="test"))
    op.create_index("ix_tool_test_jobs_purpose", "tool_test_jobs", ["purpose"])
    op.add_column("tool_test_jobs", sa.Column("run_id", sa.String(36), nullable=True))
    op.create_index("ix_tool_test_jobs_run_id", "tool_test_jobs", ["run_id"])
    op.add_column("tool_test_jobs", sa.Column("step_id", sa.String(36), nullable=True))
    op.add_column("tool_test_jobs", sa.Column("workflow_id", sa.String(36), nullable=True))
    op.add_column("tool_test_jobs", sa.Column("result_key", sa.String(255), nullable=True))
    op.add_column("tool_test_jobs", sa.Column("resume_step_id", sa.String(36), nullable=True))
    op.add_column("tool_test_jobs", sa.Column("context_snapshot", sa.JSON(), nullable=True))
    op.add_column("tool_test_jobs", sa.Column("record_snapshot", sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column("tool_test_jobs", "record_snapshot")
    op.drop_column("tool_test_jobs", "context_snapshot")
    op.drop_column("tool_test_jobs", "resume_step_id")
    op.drop_column("tool_test_jobs", "result_key")
    op.drop_column("tool_test_jobs", "workflow_id")
    op.drop_column("tool_test_jobs", "step_id")
    op.drop_index("ix_tool_test_jobs_run_id", "tool_test_jobs")
    op.drop_column("tool_test_jobs", "run_id")
    op.drop_index("ix_tool_test_jobs_purpose", "tool_test_jobs")
    op.drop_column("tool_test_jobs", "purpose")
