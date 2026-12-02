"""Builder: defaults that work — set_user_field, default_value / auto_populate, named bindings

The App Builder could only produce default configs that silently did nothing:
"default user_id to the logged-in user" became a single-template rule bound by
column name, which form submits never resolved, and name/email had no token at
all. The record pipeline now applies defaults and user auto-fill on every create
path; this refreshes the builder's tools and prompt to match:

  • new tool ai_builder.set_user_field (user column + default to current user
    + name/email auto-fill, one call)
  • add_field / update_field / create_table_with_fields take default_value and
    auto_populate, and keep `user` as a real column type
  • create_rule takes default_set_json / condition_json / apply_to; bind_rule
    resolves table / column / form-field names to ids
  • prompt: a DEFAULT VALUES section with the exact token list

Upserts EVERY row of SYSTEM_TOOLS, refreshes the App Builder agent and relinks
agent_tools, as 214 did. Also clears the literal '""' placeholder the Rules page
used to seed into new default rules — it was written into rows as two quote
characters. Idempotent, safe to re-run.

Revision ID: 217
Revises: 216
Create Date: 2026-11-06
"""
from __future__ import annotations

import json
from datetime import datetime

from alembic import op
import sqlalchemy as sa

revision = "217"
down_revision = "216"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Late import — keeps Alembic env.py from importing app code at config time.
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
    now = datetime.utcnow()

    for tool in SYSTEM_TOOLS:
        params = {
            "id": tool["id"],
            "name": tool["name"],
            "description": tool["description"],
            "code": tool["code"],
            "input_schema": json.dumps(tool["input_schema"]),
            "now": now,
        }
        existing = conn.execute(
            sa.text("SELECT id FROM tools WHERE id = :id"), {"id": tool["id"]},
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
                params,
            )
        else:
            conn.execute(
                sa.text(
                    """
                    INSERT INTO tools (
                        id, app_id, is_system, name, description, code,
                        input_schema, created_at, updated_at
                    )
                    VALUES (
                        :id, NULL, TRUE, :name, :description, :code,
                        CAST(:input_schema AS json), :now, :now
                    )
                    """
                ),
                params,
            )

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


    # The Rules page used to create default rules with the template '""' as a
    # placeholder; it meant "empty" but resolved to two literal quotes.
    conn.execute(
        sa.text(
            "UPDATE rules SET default_value_template = NULL "
            "WHERE kind = 'default' AND default_value_template = '\"\"'"
        )
    )


def downgrade() -> None:
    # Seed text only; the previous wording is not stored anywhere to restore.
    pass
