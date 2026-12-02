"""add portal_only to app_memberships (published-app-only surface gate)

A portal-only member can use the published app (and make whatever changes their
role already allows) but cannot reach the builder/configuration surface. The flag
is a surface gate, not a permission downgrade: the member keeps their role; only
the builder route tree and builder-authoring/governance endpoints are blocked.

Existing rows default to portal_only = false (full builder access, unchanged).

Revision ID: 156
Revises: 155
Create Date: 2026-06-23
"""
from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "156"
down_revision = "155"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Idempotent: the column may already exist (e.g. a dev DB that ran an earlier
    # build of this migration, or one stamped back to 154). Guard the add_column
    # on the live schema so re-applying is a no-op instead of an error.
    bind = op.get_bind()
    insp = sa.inspect(bind)
    columns = {c["name"] for c in insp.get_columns("app_memberships")}
    if "portal_only" not in columns:
        op.add_column(
            "app_memberships",
            sa.Column(
                "portal_only",
                sa.Boolean(),
                nullable=False,
                server_default=sa.false(),
            ),
        )


def downgrade() -> None:
    bind = op.get_bind()
    insp = sa.inspect(bind)
    columns = {c["name"] for c in insp.get_columns("app_memberships")}
    if "portal_only" in columns:
        op.drop_column("app_memberships", "portal_only")
