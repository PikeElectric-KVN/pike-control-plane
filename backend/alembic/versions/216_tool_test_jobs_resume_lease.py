"""Track a workflow job's resume, so a lost one is noticed

A runtime posts a workflow job's result and the run carries on from there. The
resume used to run inside that POST — through the following steps up to the
next offload, often a minute of agent calls — so the runtime's request timed
out on most results, and a result lost to a dropped connection left the run at
'wait_for_tool' for good.

The result is now recorded first and the resume runs in the background, which
these columns track:
  resume_lease_at  set when a resume claims the job (a retried POST or the
                   recovery sweep can't resume the run twice), renewed every
                   minute while it runs — a stale lease means the server died
                   mid-resume
  resumed_at       the resume is done (or was given up on)

Every job that already has a result was resumed inline by the old code, so it
is backfilled as done; otherwise the recovery sweep would take them all for
results that never got resumed.

Control database only, like 213 — `tool_test_jobs` is not Tier B.

Revision ID: 216
Revises: 215
Create Date: 2026-10-29
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "216"
down_revision = "215"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("tool_test_jobs", sa.Column("resume_lease_at", sa.DateTime(), nullable=True))
    op.add_column("tool_test_jobs", sa.Column("resumed_at", sa.DateTime(), nullable=True))
    op.execute(
        "UPDATE tool_test_jobs SET resume_lease_at = finished_at, resumed_at = finished_at "
        "WHERE purpose = 'workflow' AND finished_at IS NOT NULL"
    )


def downgrade() -> None:
    op.drop_column("tool_test_jobs", "resumed_at")
    op.drop_column("tool_test_jobs", "resume_lease_at")
