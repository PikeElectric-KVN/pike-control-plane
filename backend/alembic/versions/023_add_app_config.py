"""add config JSON field to apps

Revision ID: 023
Revises: 022
Create Date: 2026-03-30
"""
from alembic import op
import sqlalchemy as sa

revision = '023'
down_revision = '022'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('apps', sa.Column('config', sa.JSON(), nullable=True, server_default='{}'))


def downgrade() -> None:
    op.drop_column('apps', 'config')
