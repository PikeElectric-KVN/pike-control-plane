"""Untie tables from apps: drop `tables.owner_app_id`.

A table belongs to an org, not to an app. Every app in an org shares one
Postgres schema and could already reference any table in it, so the read paths
had been org-wide for a while — but `owner_app_id` was still NOT NULL with
`ON DELETE CASCADE` to `apps.id`, so the write paths still behaved as if each
table had exactly one owning app. That split caused two concrete defects:

  * app export shipped only the owner's tables, so an app using a sibling's
    table exported a bundle that could not be imported intact; and
  * deleting an app physically dropped every table it owned AND cascaded the
    metadata rows away — destroying data another app was still reading.

Both disappear once ownership does. Export is now org-scoped ("an app migration
carries all of the org's tables") and app deletion no longer touches tables.

Lossy on downgrade: the owning app id cannot be reconstructed from anything that
survives, so `downgrade` re-creates the column as NULLABLE and leaves it empty
rather than inventing an owner. Restore from a dump if the values are needed.

Revision ID: 205
Revises: 204
"""
from alembic import op
import sqlalchemy as sa

revision = "205"
down_revision = "204"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # The FK is dropped implicitly with the column; the index is not, so it goes
    # first and by name — `ix_tables_owner_app_id`, created by `index=True` on
    # the mapped column.
    op.drop_index("ix_tables_owner_app_id", table_name="tables")
    op.drop_column("tables", "owner_app_id")


def downgrade() -> None:
    # Nullable and unpopulated: see the module docstring. Re-adding it NOT NULL
    # is impossible without a value per row, and any value we could synthesise
    # here would be a guess that the application would then trust.
    op.add_column(
        "tables",
        sa.Column("owner_app_id", sa.String(length=36), nullable=True),
    )
    op.create_foreign_key(
        "tables_owner_app_id_fkey", "tables", "apps",
        ["owner_app_id"], ["id"], ondelete="CASCADE",
    )
    op.create_index("ix_tables_owner_app_id", "tables", ["owner_app_id"])
