"""create tool_test_jobs

Revision ID: 064
Revises: 063
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "064"
down_revision: Union[str, None] = "063"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "tool_test_jobs",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("app_id", sa.String(36), sa.ForeignKey("apps.id", ondelete="CASCADE"), nullable=False),
        sa.Column("tool_id", sa.String(36), sa.ForeignKey("tools.id", ondelete="CASCADE"), nullable=False),
        sa.Column("runtime_id", sa.String(36), nullable=True),
        sa.Column("code", sa.Text, nullable=False, server_default=""),
        sa.Column("input", sa.JSON, nullable=False, server_default="{}"),
        sa.Column("requested_by", sa.String(36), nullable=True),
        sa.Column("status", sa.String(20), nullable=False, server_default="pending"),
        sa.Column("result", sa.JSON, nullable=True),
        sa.Column("logs", sa.Text, nullable=True),
        sa.Column("error", sa.Text, nullable=True),
        sa.Column("duration_ms", sa.Integer, nullable=True),
        sa.Column("attempt", sa.Integer, nullable=False, server_default="0"),
        sa.Column("created_at", sa.DateTime, nullable=False),
        sa.Column("started_at", sa.DateTime, nullable=True),
        sa.Column("finished_at", sa.DateTime, nullable=True),
    )
    op.create_index("ix_tool_test_jobs_app_id", "tool_test_jobs", ["app_id"])
    op.create_index("ix_tool_test_jobs_tool_id", "tool_test_jobs", ["tool_id"])
    op.create_index("ix_tool_test_jobs_runtime_id", "tool_test_jobs", ["runtime_id"])
    op.create_index("ix_tool_test_jobs_status", "tool_test_jobs", ["status"])


def downgrade() -> None:
    op.drop_index("ix_tool_test_jobs_status", table_name="tool_test_jobs")
    op.drop_index("ix_tool_test_jobs_runtime_id", table_name="tool_test_jobs")
    op.drop_index("ix_tool_test_jobs_tool_id", table_name="tool_test_jobs")
    op.drop_index("ix_tool_test_jobs_app_id", table_name="tool_test_jobs")
    op.drop_table("tool_test_jobs")
