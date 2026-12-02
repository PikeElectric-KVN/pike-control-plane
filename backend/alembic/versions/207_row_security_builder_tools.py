"""row-security and field-permission builder tools that actually work

`ai_builder.set_row_security_filter` told the model to write a SQL fragment
with `:user_id` / `:user_email` placeholders, but row filters have only ever
been stored as `{conditions: [{field, op, value}], logic}` — and the handler
then crashed handing a plain list to `batch_set_row_filters`. Every filter an
HRMS build asked for was lost. The tool now takes those conditions directly,
validated against the table's columns, plus two additions the records layer
learned at the same time: the `{{current_user_email}}` placeholder and the
`in_related` op ("this leave request's employee has my email").

`ai_builder.set_field_permission` failed the same way and gets a fuller
description. `ai_builder.create_custom_role` passed `base_role` into a schema
that has no such field, so its roles were created with no grants at all and
their members were refused every table; it now clones the built-in role.

New: `ai_builder.set_role_access`. A role could be narrowed by row and by
field but never denied a whole table or page, so staff kept edit rights on
every reference list (departments, leave types) and saw every module page.
It writes the same specific grants the Roles page's matrix and page-visibility
panel do.

Following 204: upserts EVERY row of SYSTEM_TOOLS, refreshes the App Builder
agent and relinks agent_tools. Idempotent, safe to re-run. No schema changes.

Revision ID: 207
Revises: 206
Create Date: 2026-10-10
"""
from __future__ import annotations

import json
from datetime import datetime

from alembic import op
import sqlalchemy as sa

revision = "207"
down_revision = "206"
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


def downgrade() -> None:
    # Seed text only; the previous wording is not stored anywhere to restore.
    # Caution for anyone rolling the CODE back too: older code skips an
    # `in_related` condition as malformed, which lifts it — roles relying on
    # one would see more rows until their filters are rewritten.
    pass
