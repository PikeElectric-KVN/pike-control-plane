"""create_table_relationships

Revision ID: 010
Revises: 009
Create Date: 2024-01-01 00:00:10

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "010"
down_revision: Union[str, None] = "009"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "table_relationships",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("app_id", sa.String(36), sa.ForeignKey("apps.id", ondelete="CASCADE"), nullable=False),
        sa.Column("from_table_id", sa.String(36), sa.ForeignKey("tables.id", ondelete="CASCADE"), nullable=False),
        sa.Column("to_table_id", sa.String(36), sa.ForeignKey("tables.id", ondelete="CASCADE"), nullable=False),
        sa.Column("relationship_type", sa.String(50), nullable=False),
        sa.Column("from_field_id", sa.String(36), sa.ForeignKey("fields.id", ondelete="SET NULL"), nullable=True),
        sa.Column("canvas_x", sa.Float, nullable=False, default=0.0),
        sa.Column("canvas_y", sa.Float, nullable=False, default=0.0),
        sa.Column("created_at", sa.DateTime, nullable=False),
        sa.Column("updated_at", sa.DateTime, nullable=False),
    )
    op.create_index("ix_table_relationships_app_id", "table_relationships", ["app_id"])


def downgrade() -> None:
    op.drop_table("table_relationships")
