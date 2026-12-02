"""Widen tool_test_jobs.run_id to 64 so offloaded step tests can be saved

Testing a single workflow step runs it under a `test-<uuid>` run id (41 chars;
`routes/workflows.py`), which keeps a test from ever being taken for a real
run. When that step is a Python / tool step pinned to a runtime, the job is
written to `tool_test_jobs` — whose `run_id` was VARCHAR(36), so the insert
failed with StringDataRightTruncationError and the test never reached the
runtime. Real runs use plain 36-char ids and are unaffected.

Control database only: `tool_test_jobs` is deliberately not Tier B (see the
header of alembic_data/versions/d002_tier_b.py). Widening a VARCHAR is a
catalog-only change in Postgres — no rewrite, the index is kept.

Revision ID: 213
Revises: 212
Create Date: 2026-10-27
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "213"
down_revision = "212"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column(
        "tool_test_jobs", "run_id",
        existing_type=sa.String(36), type_=sa.String(64), existing_nullable=True,
    )


def downgrade() -> None:
    # A `test-` id would no longer fit; drop those rows first — they are
    # transient queue entries, never the record of a real run.
    op.execute("DELETE FROM tool_test_jobs WHERE length(run_id) > 36")
    op.alter_column(
        "tool_test_jobs", "run_id",
        existing_type=sa.String(64), type_=sa.String(36), existing_nullable=True,
    )
