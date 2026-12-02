"""add published_config to reports and published_layout to dashboards

Revision ID: 024
Revises: 023
Create Date: 2026-03-31
"""
from alembic import op
import sqlalchemy as sa

revision = '024'
down_revision = '023'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('reports', sa.Column('published_config', sa.JSON(), nullable=True))
    op.add_column('dashboards', sa.Column('published_layout', sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column('reports', 'published_config')
    op.drop_column('dashboards', 'published_layout')
