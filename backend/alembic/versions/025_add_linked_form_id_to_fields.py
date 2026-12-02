"""add linked_form_id to fields

Revision ID: 025
Revises: 024
Create Date: 2026-03-31
"""
from alembic import op
import sqlalchemy as sa

revision = '025'
down_revision = '024'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('fields', sa.Column('linked_form_id', sa.String(36), nullable=True))


def downgrade() -> None:
    op.drop_column('fields', 'linked_form_id')
