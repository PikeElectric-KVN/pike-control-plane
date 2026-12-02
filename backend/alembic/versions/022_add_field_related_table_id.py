"""add related_table_id to fields

Revision ID: 022
Revises: 021
Create Date: 2026-03-30
"""
from alembic import op
import sqlalchemy as sa

revision = '022'
down_revision = '021'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('fields', sa.Column('related_table_id', sa.String(36), nullable=True))


def downgrade() -> None:
    op.drop_column('fields', 'related_table_id')
