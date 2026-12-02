"""Apps: lineage_id — the same app across environments

`apps.lineage_id` identifies "this app" across installs (Dev → QA → UAT →
Prod). A fresh app's lineage is its own id; an app imported or promoted from
another environment keeps the source's lineage, so promotion matches it even
after a rename (name matching was the only signal before). Unique per org.

Revision ID: 224
Revises: 223
Create Date: 2026-11-09
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "224"
down_revision = "223"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("apps", sa.Column("lineage_id", sa.String(36), nullable=True))
    op.execute("UPDATE apps SET lineage_id = id WHERE lineage_id IS NULL")
    op.alter_column("apps", "lineage_id", existing_type=sa.String(36), nullable=False)
    op.create_index("uq_apps_org_lineage", "apps", ["org_id", "lineage_id"], unique=True)


def downgrade() -> None:
    op.drop_index("uq_apps_org_lineage", table_name="apps")
    op.drop_column("apps", "lineage_id")
