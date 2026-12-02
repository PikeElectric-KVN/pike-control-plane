"""add workflow_step_runs table

Revision ID: 016
Revises: 015
Create Date: 2026-03-24
"""
from alembic import op
import sqlalchemy as sa

revision = '016'
down_revision = '015'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'workflow_step_runs',
        sa.Column('id', sa.String(36), primary_key=True),
        sa.Column('run_id', sa.String(36), sa.ForeignKey('workflow_runs.id', ondelete='CASCADE'), nullable=False, index=True),
        sa.Column('step_id', sa.String(36), nullable=False),
        sa.Column('step_order', sa.Integer, nullable=False),
        sa.Column('action_type', sa.String(50), nullable=False),
        sa.Column('status', sa.String(20), nullable=False),
        sa.Column('error', sa.Text, nullable=True),
        sa.Column('duration_ms', sa.Integer, nullable=True),
        sa.Column('output', sa.JSON, nullable=True),
        sa.Column('logs', sa.Text, nullable=True),
        sa.Column('started_at', sa.DateTime, nullable=True),
    )


def downgrade() -> None:
    op.drop_table('workflow_step_runs')
