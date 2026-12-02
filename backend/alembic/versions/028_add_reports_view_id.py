"""add_reports_view_id

Adds view_id to reports (so reports can be based on a saved SQL view instead of
a table), makes table_id nullable, and updates its FK to ON DELETE SET NULL.

Revision ID: 028
Revises: 027
Create Date: 2024-01-01 00:00:28

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "028"
down_revision: Union[str, None] = "027"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Drop the original CASCADE FK on table_id so we can change it to SET NULL
    op.drop_constraint("reports_table_id_fkey", "reports", type_="foreignkey")
    op.drop_index("ix_reports_table_id", table_name="reports")

    # Make table_id nullable
    op.alter_column("reports", "table_id", nullable=True)

    # Re-add FK with SET NULL
    op.create_foreign_key(
        "reports_table_id_fkey",
        "reports", "tables",
        ["table_id"], ["id"],
        ondelete="SET NULL",
    )
    op.create_index("ix_reports_table_id", "reports", ["table_id"])

    # Add view_id — FK to views table omitted until views table is created
    op.add_column("reports", sa.Column("view_id", sa.String(36), nullable=True))
    op.create_index("ix_reports_view_id", "reports", ["view_id"])


def downgrade() -> None:
    op.drop_index("ix_reports_view_id", table_name="reports")
    op.drop_column("reports", "view_id")

    op.drop_index("ix_reports_table_id", table_name="reports")
    op.drop_constraint("reports_table_id_fkey", "reports", type_="foreignkey")
    op.alter_column("reports", "table_id", nullable=False)
    op.create_foreign_key(
        "reports_table_id_fkey",
        "reports", "tables",
        ["table_id"], ["id"],
        ondelete="CASCADE",
    )
    op.create_index("ix_reports_table_id", "reports", ["table_id"])
