"""add members_can_create_apps to orgs

Revision ID: 017
Revises: 016
Create Date: 2026-03-25
"""
from alembic import op
import sqlalchemy as sa

revision = '017'
down_revision = '016'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column('orgs', sa.Column('members_can_create_apps', sa.Boolean(), nullable=False, server_default=sa.true()))


def downgrade() -> None:
    op.drop_column('orgs', 'members_can_create_apps')
