"""create lookups table

Revision ID: 018
Revises: 017
Create Date: 2026-03-25
"""
from alembic import op
import sqlalchemy as sa

revision = '018'
down_revision = '017'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'lookups',
        sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('app_id', sa.String(36), sa.ForeignKey('apps.id', ondelete='CASCADE'), nullable=False, index=True),
        sa.Column('name', sa.String(255), nullable=False),
        sa.Column('description', sa.Text(), nullable=True),
        sa.Column('lookup_type', sa.String(20), nullable=False),
        sa.Column('options', sa.JSON(), nullable=True),
        sa.Column('sql_query', sa.Text(), nullable=True),
        sa.Column('value_field', sa.String(255), nullable=True),
        sa.Column('label_field', sa.String(255), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False, server_default=sa.func.now()),
        sa.Column('updated_at', sa.DateTime(), nullable=False, server_default=sa.func.now(), onupdate=sa.func.now()),
    )


def downgrade() -> None:
    op.drop_table('lookups')
