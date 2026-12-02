"""seed system tools that close the 'complete app' gap

Adds 8 new App Builder tools:
  • create_relationship       – wire two tables together (1:1 / 1:N / M:N)
  • save_workflow_steps       – actually fill in what a workflow does
  • insert_records            – seed data for demos / prototypes
  • update_field, delete_field, delete_table  – schema refinement
  • update_form_layout        – multi-step forms + child sections
  • create_validation_rule    – table-level data quality rules

With this set the App Builder agent can build a fully-functional multi-entity
app — relationships, populated rows, working workflows, customizable forms,
and field-level refinement.

Revision ID: 081
Revises: 080
Create Date: 2026-05-14
"""
from __future__ import annotations

import json
from datetime import datetime

from alembic import op
import sqlalchemy as sa

revision = "081"
down_revision = "080"
branch_labels = None
depends_on = None


def _now() -> datetime:
    return datetime.utcnow()


def upgrade() -> None:
    from app.system_tools.builder_tool_seeds import (
        SYSTEM_APP_BUILDER_AGENT_DESCRIPTION,
        SYSTEM_APP_BUILDER_AGENT_ID,
        SYSTEM_APP_BUILDER_AGENT_MAX_TOKENS,
        SYSTEM_APP_BUILDER_AGENT_MODEL,
        SYSTEM_APP_BUILDER_AGENT_NAME,
        SYSTEM_APP_BUILDER_AGENT_SYSTEM_PROMPT,
        SYSTEM_TOOLS,
    )

    conn = op.get_bind()
    now = _now()

    # Upsert every tool — picks up the 8 new rows AND refreshes any older row
    # whose source / schema changed.
    for tool in SYSTEM_TOOLS:
        existing = conn.execute(
            sa.text("SELECT id FROM tools WHERE id = :id"),
            {"id": tool["id"]},
        ).fetchone()
        if existing:
            conn.execute(
                sa.text(
                    """
                    UPDATE tools
                       SET name = :name,
                           description = :description,
                           code = :code,
                           input_schema = CAST(:input_schema AS json),
                           is_system = TRUE,
                           app_id = NULL,
                           updated_at = :now
                     WHERE id = :id
                    """
                ),
                {
                    "id": tool["id"],
                    "name": tool["name"],
                    "description": tool["description"],
                    "code": tool["code"],
                    "input_schema": json.dumps(tool["input_schema"]),
                    "now": now,
                },
            )
        else:
            conn.execute(
                sa.text(
                    """
                    INSERT INTO tools (
                        id, app_id, is_system, name, description, code,
                        input_schema, runtime_id, created_at, updated_at
                    )
                    VALUES (
                        :id, NULL, TRUE, :name, :description, :code,
                        CAST(:input_schema AS json), NULL, :now, :now
                    )
                    """
                ),
                {
                    "id": tool["id"],
                    "name": tool["name"],
                    "description": tool["description"],
                    "code": tool["code"],
                    "input_schema": json.dumps(tool["input_schema"]),
                    "now": now,
                },
            )

    # Refresh agent meta (new system prompt mentions the new tools + flows)
    conn.execute(
        sa.text(
            """
            UPDATE agents
               SET name = :name,
                   description = :description,
                   system_prompt = :system_prompt,
                   model = :model,
                   max_tokens = :max_tokens,
                   is_system = TRUE,
                   app_id = NULL,
                   updated_at = :now
             WHERE id = :id
            """
        ),
        {
            "id": SYSTEM_APP_BUILDER_AGENT_ID,
            "name": SYSTEM_APP_BUILDER_AGENT_NAME,
            "description": SYSTEM_APP_BUILDER_AGENT_DESCRIPTION,
            "system_prompt": SYSTEM_APP_BUILDER_AGENT_SYSTEM_PROMPT,
            "model": SYSTEM_APP_BUILDER_AGENT_MODEL,
            "max_tokens": SYSTEM_APP_BUILDER_AGENT_MAX_TOKENS,
            "now": now,
        },
    )

    # Re-attach every system tool to the App Builder agent (now 20 tools total)
    conn.execute(
        sa.text("DELETE FROM agent_tools WHERE agent_id = :aid"),
        {"aid": SYSTEM_APP_BUILDER_AGENT_ID},
    )
    for idx, tool in enumerate(SYSTEM_TOOLS):
        conn.execute(
            sa.text(
                """
                INSERT INTO agent_tools (agent_id, tool_id, sort_order)
                VALUES (:aid, :tid, :ord)
                """
            ),
            {"aid": SYSTEM_APP_BUILDER_AGENT_ID, "tid": tool["id"], "ord": idx},
        )


def downgrade() -> None:
    new_ids = [
        "00000000-0000-4000-8001-00000000000d",  # create_relationship
        "00000000-0000-4000-8001-00000000000e",  # save_workflow_steps
        "00000000-0000-4000-8001-00000000000f",  # insert_records
        "00000000-0000-4000-8001-000000000010",  # update_field
        "00000000-0000-4000-8001-000000000011",  # delete_field
        "00000000-0000-4000-8001-000000000012",  # delete_table
        "00000000-0000-4000-8001-000000000013",  # update_form_layout
        "00000000-0000-4000-8001-000000000014",  # create_validation_rule
    ]
    conn = op.get_bind()
    for tid in new_ids:
        conn.execute(sa.text("DELETE FROM tools WHERE id = :id"), {"id": tid})
