"""add display_name to tables

Revision ID: 021
Revises: 020
Create Date: 2026-03-29
"""
from alembic import op
import sqlalchemy as sa

revision = '021'
down_revision = '020'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('tables', sa.Column('display_name', sa.String(255), nullable=True))


def downgrade() -> None:
    op.drop_column('tables', 'display_name')
