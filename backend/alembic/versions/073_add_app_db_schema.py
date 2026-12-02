"""add db_schema column to apps for per-app Postgres schemas

New apps provision a dedicated Postgres schema (e.g. `app_acme_a1b2c3`) and
their physical tables live there as human-readable names (e.g. `customers`).
Existing apps keep their tables in `public` as `tbl_{uuid}` — `db_schema`
stays NULL for them.

Revision ID: 073
Revises: 072
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "073"
down_revision: Union[str, None] = "072"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("apps", sa.Column("db_schema", sa.String(length=63), nullable=True))
    op.create_unique_constraint("uq_apps_db_schema", "apps", ["db_schema"])


def downgrade() -> None:
    op.drop_constraint("uq_apps_db_schema", "apps", type_="unique")
    op.drop_column("apps", "db_schema")
