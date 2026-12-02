"""drop the app_tables link — table visibility is org-wide now

`app_tables` let an app opt into a table owned by a sibling app. That made
sense when each app owned its own Postgres schema and reaching a foreign table
meant reaching into a foreign namespace. After migration 191 every app in an
org writes into the SAME schema, so the link records a permission that the
storage layout no longer restricts: any app in the org can reference any table
in the org.

Dropping the rows is not a loss of access — it is a widening. Everything a link
used to grant is now granted by default; what the link used to *withhold*
(read-only access to a linked table, via `app_tables.access`) is not preserved.
Authorization is untouched: PermissionService never read this table, and
read/write is still decided per app by roles, field permissions and row filters.

Revision ID: 192
Revises: 191
"""
import logging
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "192"
down_revision: Union[str, None] = "191"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

log = logging.getLogger("alembic.runtime.migration")


def upgrade() -> None:
    conn = op.get_bind()
    # Log what we're discarding so a support question ("app X used to see
    # table Y as read-only") is answerable from the migration output.
    count = conn.execute(sa.text("SELECT count(*) FROM app_tables")).scalar_one()
    read_only = conn.execute(
        sa.text("SELECT count(*) FROM app_tables WHERE access <> 'read_write'")
    ).scalar_one()
    log.info(
        "192: dropping app_tables (%s links, %s of them read-only). "
        "All org tables are now visible to all apps in the org.",
        count, read_only,
    )
    op.drop_table("app_tables")


def downgrade() -> None:
    """Recreates the empty table. The links themselves are NOT restored — they
    were discarded on upgrade and cannot be reconstructed."""
    op.create_table(
        "app_tables",
        sa.Column("id", sa.String(length=36), primary_key=True),
        sa.Column(
            "app_id", sa.String(length=36),
            sa.ForeignKey("apps.id", ondelete="CASCADE"), nullable=False,
        ),
        sa.Column(
            "table_id", sa.String(length=36),
            sa.ForeignKey("tables.id", ondelete="CASCADE"), nullable=False,
        ),
        sa.Column("access", sa.String(length=50), nullable=False, server_default="read_write"),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("app_id", "table_id", name="uq_app_table"),
    )
    op.create_index("ix_app_tables_app_id", "app_tables", ["app_id"])
    op.create_index("ix_app_tables_table_id", "app_tables", ["table_id"])
