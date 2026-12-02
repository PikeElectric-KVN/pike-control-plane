"""add icon_color to apps

Revision ID: 020
Revises: 019
Create Date: 2026-03-26
"""
from alembic import op
import sqlalchemy as sa

revision = '020'
down_revision = '019'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('apps', sa.Column('icon_color', sa.String(20), nullable=True))


def downgrade() -> None:
    op.drop_column('apps', 'icon_color')
