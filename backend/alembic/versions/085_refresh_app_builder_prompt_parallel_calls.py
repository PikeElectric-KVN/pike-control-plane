"""refresh App Builder system prompt with parallel-tool-call guidance

The agent kept hitting the 25-iteration cap on full "build me an app" prompts
because it was making one tool call per turn even when several were
independent. Bumped the loop's default cap to 60 in code, and added an
explicit "BATCH INDEPENDENT TOOL CALLS" rule to the prompt — Claude can emit
multiple tool_use blocks per assistant turn and the agent loop executes
them together. This migration pushes the updated prompt onto the live agent
row.

Revision ID: 085
Revises: 084
Create Date: 2026-05-15
"""
from __future__ import annotations

from datetime import datetime

from alembic import op
import sqlalchemy as sa

revision = "085"
down_revision = "084"
branch_labels = None
depends_on = None


def upgrade() -> None:
    from app.system_tools.builder_tool_seeds import (
        SYSTEM_APP_BUILDER_AGENT_ID,
        SYSTEM_APP_BUILDER_AGENT_SYSTEM_PROMPT,
    )

    op.get_bind().execute(
        sa.text(
            """
            UPDATE agents
               SET system_prompt = :system_prompt,
                   updated_at    = :now
             WHERE id = :id
            """
        ),
        {
            "id": SYSTEM_APP_BUILDER_AGENT_ID,
            "system_prompt": SYSTEM_APP_BUILDER_AGENT_SYSTEM_PROMPT,
            "now": datetime.utcnow(),
        },
    )


def downgrade() -> None:
    # Prompt-only change — leave the new prompt in place on downgrade.
    pass
